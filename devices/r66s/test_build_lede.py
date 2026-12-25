import importlib.util
import os
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import patch
from types import SimpleNamespace

p = Path(__file__).with_name('build-lede.py')
spec = importlib.util.spec_from_file_location('build_lede', p)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class Diagnostic(unittest.TestCase):
    def report(self, s):
        return mod.summaries(BytesIO(s + b"\nmake[3]: *** [Makefile:51: compile] Error 1\n"))

    def test_missing_header(self):
        first = b"src/core/ngx_event_openssl.c:27:9: fatal error: openssl/ssl.h: No such file or directory"
        self.assertEqual(self.report(first + b"\n" + first),
                         ["file or header missing at ngx_event_openssl.c:27 (openssl/ssl.h)"])

    def test_secrets_not_echoed(self):
        for p in (b"./configure: error: SECRET", b"blah: undefined reference to https://evil/?token=SECRET",
                  b"env PASSWORD=SECRET", b"::warning::SECRET", b"src/core/ngx_abc.c:2: error: SECRET", b"ngx_top_secret.c:4: error: SECRET"):
            self.assertNotIn("secret", repr(self.report(p)).lower())

    def test_successful_nginx_no_diagnostic(self):
        self.assertEqual(mod.summaries(BytesIO(b"probe: error: expected compiler feature missing\n")), [])

    def test_limits(self):
        rows = [b"ngx_x.c:%d: error: nonsense" % i for i in range(1, 100)]
        self.assertEqual(len(self.report(b"\n".join(rows))), 8)
        self.assertIn("no recognized", self.report(rows[0] + b"\n" + b"z" * mod.MAX_BYTES)[0])

    def test_make_only_once_and_returns_original_status(self):
        calls = []
        def fake(args, **kwargs):
            if args[0] == "git":
                return SimpleNamespace(returncode=0, stdout=b'x' * 65536)
            calls.append(args)
            return SimpleNamespace(returncode=17)
        with patch.object(mod.subprocess, "run", fake):
            self.assertEqual(mod.main("4"), 17)
        self.assertEqual(len(calls), 1)
        self.assertIn("-j4", calls[0])
        self.assertIn(mod.SELECT, calls[0])
        self.assertFalse(any(a.startswith('-j1') or a.startswith('V=') for a in calls[0]))
        directory = next(a[14:] for a in calls[0] if a.startswith('BUILD_LOG_DIR='))
        self.assertFalse(Path(directory).exists())

    @unittest.skipUnless(os.getenv("LEDE_SOURCE"), "set LEDE_SOURCE to test upstream's real make rules")
    def test_native_parallel_logging_scope(self):
        src = Path(os.environ["LEDE_SOURCE"]).resolve(strict=True)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "Makefile").write_text("SHELL=/bin/bash\ninclude $(NATIVE)/include/verbose.mk\n"
                "world:\n\t+$(SUBMAKE) -f Driver -r both\n")
            (root / "Driver").write_text("SHELL=/bin/bash\ninclude $(NATIVE)/include/verbose.mk\n"
                "include $(NATIVE)/include/debug.mk\nDEFAULT_SUBDIR_TARGETS:=compile\nSCRIPT_DIR:=$(NATIVE)/scripts\n"
                "package/builddirs:=feeds/packages/nginx feeds/packages/other\npackage/feeds/packages/nginx/variants:=plain ssl\n"
                "include $(NATIVE)/include/subdir.mk\n$(eval $(call subdir,package))\n"
                "both: package/feeds/packages/other/compile package/feeds/packages/nginx/compile\n")
            for pkg in ("nginx", "other"):
                loc = root / "package/feeds/packages" / pkg
                loc.mkdir(parents=True)
                (loc / "Makefile").write_text("compile:\n\t@echo PRIVATE-STDOUT-$(BUILD_VARIANT)\n"
                    "\t@echo PRIVATE-STDERR-$(BUILD_VARIANT) >&2\n"
                    '\t@if test "$(BUILD_VARIANT)" = ssl; then echo "ngx_event_openssl.c:27:9: fatal error: openssl/ssl.h: No such file or directory" >&2; exit 1; fi\n')
            logs = root / "logs"
            r = subprocess.run(["make", "-j4", "NATIVE=" + str(src), "BUILD_LOG_DIR=" + str(logs), mod.SELECT],
                               cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
            self.assertEqual(r.returncode, 2)
            self.assertNotIn(b"PRIVATE-", r.stdout)
            self.assertEqual([p.relative_to(logs) for p in logs.rglob("*.txt")], [mod.REL])
            with (logs / mod.REL).open("rb") as log:
                contents = log.read()
                self.assertIn(b"PRIVATE-STDOUT-ssl", contents)
                self.assertIn(b"PRIVATE-STDERR-ssl", contents)
                self.assertIn("file or header missing at ngx_event_openssl.c:27 (openssl/ssl.h)", mod.summaries(log))

    def test_bad_jobs(self):
        with self.assertRaises(ValueError), patch.object(mod.subprocess, "run") as run:
            mod.main("4 V=s")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
