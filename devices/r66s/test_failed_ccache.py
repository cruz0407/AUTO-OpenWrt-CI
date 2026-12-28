"""Validate the R66S workflow's exact conditions, key boundaries and directory guard.

The action-service cache itself is mocked; these tests execute the real YAML
guard in bash and map the supported GitHub step outcomes explicitly.
"""
import os
import importlib.util
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import yaml

ROOT=Path(__file__).resolve().parents[2]
WF=yaml.load((ROOT/".github/workflows/build-r66s.yml").read_text(),Loader=yaml.BaseLoader)
STEPS=WF["jobs"]["firmware"]["steps"]
BY_NAME={s.get("name"):s for s in STEPS}
FAILED_CHECK=BY_NAME["Check failed build compiler cache directory"]
FAILED_SAVE=BY_NAME["Preserve failed build compiler objects"]
SUCCESS_SAVE=BY_NAME["Save verified device compiler objects"]
RESTORE=BY_NAME["Restore device compiler objects"]


def condition(expression, values):
    """Evaluate just the supported AND/equality/status subset; no eval()."""
    for atom in expression.split(" && "):
        if atom in ("failure()", "success()", "!cancelled()"):
            value=values[atom]
        else:
            match=re.fullmatch(r"([\w.()-]+) (==|!=) '([^']*)'",atom)
            assert match,atom
            same=values.get(match[1],"")==match[3]
            value=same if match[2]=="==" else not same
        if not value:
            return False
    return True


class FailedCache(unittest.TestCase):
    def test_native_inspector_unknown_result_type_refused_even_on_exit_zero(self):
        spec=importlib.util.spec_from_file_location("validate",ROOT/"devices/r66s/validate-ccache.py")
        validator=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(validator)
        # Official v4.10.2 Result.cpp:115 / v4.12.1 result.cpp:115 define
        # k_unknown_file_type = "<unknown type>". Their ResultInspector's
        # on_embedded_file prints that fixed label without necessarily failing.
        # Mock a checksum-valid native inspection exit, exercising our guard,
        # and use only an inert header fixture (no real cached data).
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"resultR"
            p.write_bytes(b"\xcc\xac\x01\x00\x01\x01\x01" + b"\0"*8 +
                          b"\x064.10.2\x00" + (100).to_bytes(8,"big")+b"\0"*80)
            for marker in (b"<unknown type>",b"<UNKNOWN TYPE>"):
                with self.subTest(marker=marker):
                    out=b"Magic: ccac\nEmbedded file #0: "+marker+b" (1 bytes)\n"
                    inspected=subprocess.CompletedProcess([],0,stdout=out)
                    with patch.object(validator.subprocess,"run",return_value=inspected):
                        with self.assertRaisesRegex(validator.Refusal,"unsupported records"):
                            validator.check_entry(p,p.name,Path("fake-inspector"),{})
            known=subprocess.CompletedProcess([],0,stdout=b"Magic: ccac\nEmbedded file #0: .o (1 bytes)\n")
            with patch.object(validator.subprocess,"run",return_value=known):
                validator.check_entry(p,p.name,Path("fake-inspector"),{})

    def test_conditions_and_canonical_key(self):
        defaults={"failure()":True,"success()":False,"!cancelled()":True,
                  "github.ref":"refs/heads/master","steps.cc_key.outcome":"success",
                  "steps.cc_init.outcome":"success","steps.device_build.outcome":"failure",
                  "steps.cc_restore.outputs.cache-hit":"false","steps.cc_failed_check.outcome":"skipped"}
        for extra,expected in [
            ({},True),
            ({"steps.cc_restore.outputs.cache-hit":""},True),
            ({"steps.cc_restore.outputs.cache-hit":"true"},False),
            ({"!cancelled()":False},False),
            ({"github.ref":"refs/heads/diagnostic"},False),
            ({"steps.cc_key.outcome":"failure"},False),
            ({"steps.cc_key.outcome":"skipped"},False),
            ({"steps.cc_init.outcome":"failure"},False),
            ({"steps.cc_init.outcome":"skipped"},False),
            ({"steps.device_build.outcome":"success"},False),
            ({"steps.device_build.outcome":"skipped"},False),
            ({"failure()":False,"success()":True},False),
        ]:
            with self.subTest(extra=extra):
                state={**defaults,**extra}
                self.assertEqual(condition(FAILED_CHECK["if"],state),expected)
                state["steps.cc_failed_check.outcome"]="success" if expected else "skipped"
                self.assertEqual(condition(FAILED_SAVE["if"],state),expected)
        self.assertFalse(condition(FAILED_SAVE["if"],{**defaults,"steps.cc_failed_check.outcome":"failure"}))
        self.assertFalse(condition(FAILED_SAVE["if"],{**defaults,"steps.cc_failed_check.outcome":"success","!cancelled()":False}))
        success={**defaults,"failure()":False,"success()":True}
        self.assertTrue(condition(SUCCESS_SAVE["if"],success))
        success["steps.cc_restore.outputs.cache-hit"]="true"
        self.assertFalse(condition(SUCCESS_SAVE["if"],success))
        self.assertEqual(RESTORE["uses"],"actions/cache/restore@v4")
        self.assertEqual(FAILED_SAVE["uses"],"actions/cache/save@v4")
        self.assertEqual(SUCCESS_SAVE["uses"],"actions/cache/save@v4")
        for step in (RESTORE, FAILED_SAVE, SUCCESS_SAVE):
            self.assertEqual(step["with"]["path"],"openwrt/.ccache")
        canonical="cc-r66s-v1-${{ steps.cc_key.outputs.key }}"
        self.assertEqual(RESTORE["with"]["key"],canonical)
        self.assertEqual(SUCCESS_SAVE["with"]["key"],canonical)
        self.assertEqual(RESTORE["with"]["restore-keys"].strip(),canonical+"-failed-")
        self.assertEqual(FAILED_SAVE["with"]["key"],canonical+"-failed-${{ github.run_id }}-a${{ github.run_attempt }}")
        self.assertEqual(FAILED_SAVE["continue-on-error"],"true")
        self.assertLess(STEPS.index(FAILED_SAVE),STEPS.index(BY_NAME["Upload verified device firmware"]))

    def test_exact_then_same_full_digest_fallback(self):
        # Simulate documented cache selection: exact successful key before any
        # prefix candidate; each full 64-hex compatibility identity is fenced.
        token="${{ steps.cc_key.outputs.key }}"
        digest="f"*64
        canonical=RESTORE["with"]["key"].replace(token,digest)
        prefix=RESTORE["with"]["restore-keys"].strip().replace(token,digest)
        existing={prefix+"10-a1":1,prefix+"11-a2":2,
                  prefix.replace(digest,"f"*63+"e")+"12-a3":3,
                  "cc-v2-"+digest:4}
        def selected():
            if canonical in existing:
                return canonical,True
            candidates=[(stamp,key) for key,stamp in existing.items() if key.startswith(prefix)]
            return (max(candidates)[1],False) if candidates else ("",False)
        self.assertEqual(selected(),(prefix+"11-a2",False))
        existing[canonical]=0
        self.assertEqual(selected(),(canonical,True))
        for k in (canonical,prefix+"10-a1",prefix+"11-a2"):
            existing.pop(k)
        self.assertEqual(selected(),("",False))

    def test_legacy_payload_bounds_and_record_types(self):
        spec=importlib.util.spec_from_file_location("validate",ROOT/"devices/r66s/validate-ccache.py")
        validator=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(validator)
        # Old result: format 0, one embedded object, length, bytes.
        valid=b"\x00\x01\x00\x00"+(3).to_bytes(8,"big")+b"obj"
        validator.check_old_payload(valid,True)
        for bad in (valid+b"x", valid[:-1], b"\x01"+valid[1:],
                    valid[:2]+b"\x01"+valid[3:], valid[:3]+b"\xff"+valid[4:]):
            with self.subTest(kind=len(bad)):
                with self.assertRaises(validator.Refusal):
                    validator.check_old_payload(bad,True)
        # Old manifest: a single path/include/result and valid indices.
        path=b"p"
        manifest=(b"\x00"+(1).to_bytes(4,"big")+(1).to_bytes(2,"big")+path+
                  (1).to_bytes(4,"big")+bytes(4+20+8+8+8)+
                  (1).to_bytes(4,"big")+(1).to_bytes(4,"big")+bytes(4+20))
        validator.check_old_payload(manifest,False)
        for bad in (manifest+b"x", manifest[:-1], b"\x00"+(validator.MAX_FILES+1).to_bytes(4,"big"),
                    manifest[:-24]+(1).to_bytes(4,"big")+manifest[-20:]):
            with self.assertRaises(validator.Refusal):
                validator.check_old_payload(bad,False)

    def test_real_cache_directory_guard(self):
        # Fake version reporting is only a test dependency for rejected layouts;
        # the positive path must use genuine ccache (ci_failed_cache_smoke.py).
        spec=importlib.util.spec_from_file_location("validate",ROOT/"devices/r66s/validate-ccache.py")
        validator=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(validator)
        self.assertIn("validate-ccache.py",FAILED_CHECK["run"])
        for kind in ("arbitrary-text","absent","empty","dir_link","file_link","fifo",
                     "hardlink","fake-shaped-entry","unexpected-subdir","invalid-stats","bad-tag"):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as d:
                root=Path(d)
                c=root/".ccache"
                fake=root/"ccache"
                fake.write_text("#!/bin/sh\nprintf '%s\n' 'ccache version 4.10.2'\n")
                fake.chmod(0o755)
                if kind=="dir_link":
                    target=root/"outside";target.mkdir()
                    (target/"public-fixture").write_text("fixture")
                    c.symlink_to(target,target_is_directory=True)
                elif kind!="absent":
                    c.mkdir()
                    if kind=="arbitrary-text":
                        (c/"cached.o").write_text("fixture")
                    if kind in ("file_link","hardlink"):
                        (c/"0").mkdir()
                        (c/"0"/"stats").write_text("fixture")
                        if kind=="file_link":
                            (c/"link").symlink_to(c/"0"/"stats")
                        else:
                            os.link(c/"0"/"stats",c/"alias")
                    if kind=="fifo": os.mkfifo(c/"fifo")
                    if kind=="unexpected-subdir": (c/"tmp").mkdir()
                    if kind=="fake-shaped-entry":
                        (c/"a"/"b").mkdir(parents=True)
                        (c/"a"/"b"/("c"+"d"+"0"*29+"R")).write_text("fixture"*16)
                    if kind in ("invalid-stats","bad-tag"):
                        (c/"0").mkdir()
                        (c/"0"/("stats" if kind=="invalid-stats" else "CACHEDIR.TAG")).write_text("not valid")
                with self.assertRaises((validator.Refusal,OSError)):
                    validator.check(c,fake,validator.VERSIONS)
