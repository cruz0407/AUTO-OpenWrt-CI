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

    def test_configure_known_and_benign(self):
        ignored = b'./configure: error: ignoring invalid option "--token=PRIVATE_TOKEN"'
        self.assertEqual(self.report(ignored),
                         ["failed; no recognized compiler/configure diagnostic in retained window"])
        for error, label in (
            (b"SSL modules require the OpenSSL library.", "configure could not use OpenSSL"),
            (b"the HTTP rewrite module requires the PCRE library.", "configure could not use PCRE"),
            (b"the HTTP gzip module requires the zlib library.", "configure could not use zlib"),
            (b"the invalid value in --with-ld-opt=PRIVATE_PATH", "configure rejected linker flags"),
            (b"no /PRIVATE_PATH/nginx-ubus-module/config was found", "configure missing ubus module metadata"),
        ):
            with self.subTest(label=label):
                self.assertEqual(self.report(ignored + b"\n./configure: error: " + error), [label])

    def test_warning_categories_and_privacy(self):
        rows = b"\n".join([
            b"/PRIVATE_PATH/nginx-naxsi/naxsi_src/naxsi_utils.c:381:7: error: PRIVATE_MESSAGE [-Werror=stringop-overflow=]",
            b"/PRIVATE_PATH/nginx-naxsi/naxsi_src/naxsi_utils.c:385:5: error: PRIVATE_MESSAGE [-Werror=stringop-overflow=]",
            b"/PRIVATE_PATH/nginx-naxsi/naxsi_src/naxsi_skeleton.c:417:3: error: PRIVATE_MESSAGE [-Werror=stringop-truncation]",
            b"/PRIVATE_PATH/nginx-ubus-module/src/ngx_http_ubus_module.c:114:12: error: PRIVATE_MESSAGE [-Werror=pointer-sign]",
            b"/PRIVATE_PATH/nginx-ubus-module/src/ngx_http_ubus_module.c:180:9: error: PRIVATE_MESSAGE [-Werror=unused-variable]",
            b"/PRIVATE_PATH/nginx-ubus-module/src/ngx_http_ubus_module.c:292:1: error: PRIVATE_MESSAGE [-Werror=return-type]",
            b"/PRIVATE_PATH/libubox/utils.h:126:31: error: PRIVATE_MESSAGE [-Werror=pointer-arith]",
            b"/PRIVATE_PATH/libubox/blob.h:246:18: error: PRIVATE_MESSAGE [-Werror=sign-compare]",
            b"/PRIVATE_PATH/ngx_private_token.c:111:1: error: PRIVATE_MESSAGE [-Werror=invalid-secret-option]",
        ])
        output = self.report(rows)
        self.assertEqual(output, [
            "compiler rejected potential string overflow at naxsi_utils.c:381",
            "compiler rejected potentially truncated string at naxsi_skeleton.c:417",
            "compiler rejected differing pointer signedness at ngx_http_ubus_module.c:114",
            "compiler rejected unused variable at ngx_http_ubus_module.c:180",
            "compiler rejected function return type at ngx_http_ubus_module.c:292",
            "compiler rejected pointer arithmetic at libubox utils.h:126",
            "compiler rejected differing integer signedness at libubox blob.h:246",
            "tool reported an error at nginx source line 111",
        ])
        self.assertNotIn("private", repr(output).lower())

    def test_failed_component_hints_are_fixed(self):
        data = (b"checking for OpenSSL library in /PRIVATE_PATH/ ... not found\n"
                b"checking for OpenSSL library ... found\n"
                b"creating objs/Makefile\n"
                b"make[1]: *** [objs/Makefile:1234: objs/addon/naxsi_src/naxsi_utils.o] Error 1\n")
        output = mod.summaries(BytesIO(data))
        self.assertEqual(output, ["failed; no recognized compiler/configure diagnostic in retained window",
                                  "make reported a failed NAXSI object", "configure reached nginx makefile generation"])
        data = b"checking for OpenSSL library in /PRIVATE_PATH/ ... not found\n"
        self.assertIn("last recorded OpenSSL configure check: not found", self.report(data))
        self.assertNotIn("PRIVATE_PATH", repr(self.report(data)))

    def test_bad_jobs(self):
        with self.assertRaises(ValueError), patch.object(mod.subprocess, "run") as run:
            mod.main("4 V=s")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
