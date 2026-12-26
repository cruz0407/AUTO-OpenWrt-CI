"""Validate the R66S workflow's exact conditions, key boundaries and directory guard.

The action-service cache itself is mocked; these tests execute the real YAML
guard in bash and map the supported GitHub step outcomes explicitly.
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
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

    def test_real_cache_directory_guard(self):
        script=FAILED_CHECK["run"]
        for kind,expected in [("regular",True),("absent",False),("empty",False),
                              ("dir_link",False),("file_link",False),("fifo",False),
                              ("hardlink",False)]:
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as d:
                root=Path(d); c=root/".ccache"
                if kind=="dir_link":
                    target=root/"outside";target.mkdir()
                    (target/"public-fixture").write_text("fixture")
                    c.symlink_to(target,target_is_directory=True)
                elif kind!="absent":
                    c.mkdir()
                    if kind!="empty":
                        (c/"cached.o").write_text("fixture")
                    if kind=="file_link":
                        (c/"link").symlink_to(c/"cached.o")
                    if kind=="fifo":
                        os.mkfifo(c/"fifo")
                    if kind=="hardlink":
                        os.link(c/"cached.o",c/"alias")
                result=subprocess.run(["bash","-e","-o","pipefail","-c",script],
                                     cwd=root,capture_output=True,text=True)
                self.assertEqual(result.returncode==0,expected)
                self.assertEqual(result.stdout,"")
