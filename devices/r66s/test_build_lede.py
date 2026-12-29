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
                    '\t@if test "$(BUILD_VARIANT)" = ssl; then $(MAKE) -f Child; fi\n')
                (loc / "Child").write_text('all:\n\t@echo "PRIVATE-NESTED-STDERR" >&2\n'
                    '\t@echo "ngx_event_openssl.c:27:9: fatal error: openssl/ssl.h: No such file or directory" >&2; exit 1\n')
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
                self.assertIn(b"PRIVATE-NESTED-STDERR", contents)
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

    def test_tool_origins_and_long_colored_line(self):
        for line, expected in (
            (b"/PRIVATE/bin/ccache: error: PRIVATE", "ccache reported an error"),
            (b"/PRIVATE/bin/aarch64-openwrt-linux-musl-gcc.bin: error: PRIVATE", "compiler driver reported an error"),
            (b"collect2: error: PRIVATE", "compiler link driver reported an error"),
            (b"/PRIVATE/aarch64-openwrt-linux-musl-ld: error: PRIVATE", "linker reported an error"),
            (b"install: cannot open /PRIVATE: Permission denied", "tool reported permission denied"),
            (b"ccache: error: PRIVATE" + b"X" * 4000, "ccache reported an error"),
            (b"\x1b[1m/PRIVATE/nginx-naxsi/naxsi_src/naxsi_utils.c:381:7:\x1b[31m error:\x1b[0m PRIVATE" + b"X" * 4000 + b" [-Werror=stringop-overflow=]",
             "compiler rejected potential string overflow at naxsi_utils.c:381"),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(self.report(line), [expected])
                self.assertNotIn("PRIVATE", repr(self.report(line)))

    def test_failure_phase_labels(self):
        for suffix, expected in (
            (b"/.configured_ABC_PRIVATE", "make reported a failed OpenWrt configure stamp"),
            (b"/.built", "make reported a failed OpenWrt build/install stamp"),
            (b"/.prepared_ABC_PRIVATE", "make reported a failed OpenWrt prepare stamp"),
            (b"/.pkgdir/PRIVATE/.installed", "make reported a failed package staging target"),
        ):
            data = b"tool: error: PRIVATE\ncreating objs/Makefile\nmake[3]: *** [Makefile:1: /PRIVATE" + suffix + b"] Error 1\n"
            got = mod.summaries(BytesIO(data))
            self.assertEqual(got, ["tool reported an error", expected, "configure reached nginx makefile generation"])
            self.assertNotIn("PRIVATE", repr(got))

    def test_native_phase_markers_without_reading_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(mod.phase_hint(root), "native package phase markers unavailable")
            package = root / "build_dir/target-aarch64_generic_musl/nginx-ssl/nginx-1.21.3"
            package.mkdir(parents=True)
            self.assertEqual(mod.phase_hint(root), "native configure completion stamp absent")
            (package / ".configured_PRIVATE").touch()
            self.assertEqual(mod.phase_hint(root), "native configure completion stamp present; build/install start stamp absent")
            (package / ".built_check").touch()
            self.assertEqual(mod.phase_hint(root), "native build/install started; completion stamp absent")
            (package / "objs").mkdir()
            (package / "objs/nginx").write_bytes(b"PRIVATE CONTENT MUST NOT BE READ")
            self.assertEqual(mod.phase_hint(root), "native build/install started; nginx binary file present; completion stamp absent")
            (package / ".built").touch()
            self.assertEqual(mod.phase_hint(root), "native build/install completion stamp present")
            (package.parent / "nginx-2.0.0").mkdir()
            self.assertEqual(mod.phase_hint(root), "native package phase markers unavailable")

    def test_packaging_diagnostics_hide_unknown_names(self):
        data = (b"configure reached PRIVATE\n"
                b"Package nginx-ssl is missing dependencies for the following libraries:\n"
                b"libpcre.so.1\nlibPRIVATE.so.9\n"
                b"make[2]: *** [Makefile:12: /PRIVATE/pkg] Error 1\n")
        actual = mod.summaries(BytesIO(data))
        self.assertEqual(actual, ["package dependency check failed for nginx-ssl: libpcre.so.1; 1 unclassified entries"])
        self.assertNotIn("PRIVATE", repr(actual))
        for line, label in (
            (b"install: cannot stat /PRIVATE/foo: No such file or directory", "package file operation could not locate source"),
            (b"rstrip.sh: strip command not defined (STRIP variable not set)", "package strip command missing"),
            (b"/PRIVATE/bin/aarch64-openwrt-linux-musl-strip: error: PRIVATE", "package ELF scan/strip utility reported an error"),
            (b"*** Error: Directory /PRIVATE has no CONTROL subdirectory.", "ipkg-build CONTROL directory missing"),
        ):
            self.assertEqual(self.report(line), [label])
            self.assertNotIn("PRIVATE", repr(self.report(line)))

    def test_packaging_metadata_bounded_and_symlinks_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = root / "staging_dir/target-aarch64_generic_musl/pkginfo"
            info.mkdir(parents=True)
            (info / "nginx-ssl.missing").write_bytes(b"libpcre.so.1\nlibPRIVATE.so.0\n")
            (info / "nginx-ssl.provides").write_bytes(b"libc.so\n")
            (info / "nginx.missing").symlink_to(info / "nginx-ssl.missing")
            package = root / "build_dir/target-aarch64_generic_musl/nginx-ssl/nginx-1.21.3"
            elf = package / "ipkg-install/usr/sbin/nginx"
            elf.parent.mkdir(parents=True)
            (package / ".pkgdir").mkdir()
            (package / ".pkgdir/nginx-ssl.installed").touch()
            header = bytearray(64)
            header[:6] = b"\x7fELF\x02\x01"
            header[18:20] = b"\xb7\x00"
            elf.write_bytes(header)

            def fake_readelf(args, **kwargs):
                self.assertEqual(args[:3], ["/usr/bin/readelf", "-d", "--"])
                self.assertEqual(kwargs["timeout"], 5)
                kwargs["stdout"].write(b"(NEEDED) Shared library: [libpcre.so.1]\n"
                                       b"(NEEDED) Shared library: [libc.so]\n"
                                       b"(NEEDED) Shared library: [libPRIVATE.so.1]\n")
                return SimpleNamespace(returncode=0)

            with patch.object(mod.subprocess, "run", fake_readelf):
                out = mod.packaging_evidence(root)
            self.assertIn("native nginx-ssl missing dependency record: libpcre.so.1; 1 unclassified entries", out)
            self.assertIn("native nginx-ssl package staging install marker present", out)
            self.assertIn("native nginx ELF NEEDED not listed in provider record: libpcre.so.1; 1 unclassified entries", out)
            self.assertNotIn("PRIVATE", repr(out))
            self.assertFalse(any(x.startswith("native nginx missing") for x in out))
            (info / "nginx-ssl.missing").write_bytes(b"x" * (mod.MAX_META + 1))
            self.assertIsNone(mod.bounded_lines(info / "nginx-ssl.missing"))
            self.assertIsNone(mod.elf_needed(info / "nginx-ssl.provides"))

    @unittest.skipUnless(os.getenv("NGINX_ARM_ELF"), "set NGINX_ARM_ELF to verify a real AArch64 binary")
    def test_real_aarch64_elf_needed(self):
        nt = mod.elf_needed(Path(os.environ["NGINX_ARM_ELF"]))
        self.assertIsNotNone(nt)
        self.assertIn(b"libc.so", nt)
        self.assertIn(b"libssl.so.3", nt)

    @unittest.skipUnless(os.getenv("LEDE_PACKAGE_SOURCE") and os.getenv("NGINX_CHECK_ELF"),
                         "set exact upstream CheckDependencies and a working nginx ELF")
    def test_native_packaging_dependency_check(self):
        src = Path(os.environ["LEDE_PACKAGE_SOURCE"])
        upstream = (src / "package-ipkg.mk").read_text()
        a = upstream.index("  define CheckDependencies")
        b = upstream.index("  endef", a) + len("  endef")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg").mkdir()
            (root / "pkginfo").mkdir()
            (root / "tempdir").mkdir()
            (root / "pkg/nginx").write_bytes(Path(os.environ["NGINX_CHECK_ELF"]).read_bytes())
            script = root / "gen-dependencies.sh"
            script.write_bytes((src / "gen-dependencies.sh").read_bytes())
            script.chmod(0o700)
            rules = ("SHELL:=/bin/bash\nPKG_INFO_DIR:=$(CURDIR)/pkginfo\n"
                     "IDIR_nginx-ssl:=$(CURDIR)/pkg\nSCRIPT_DIR:=$(CURDIR)\n"
                     "XARGS:=xargs -r\nTARGET_CROSS:=\n" + upstream[a:b] +
                     "\ndefine test\nall:\n\t$(CheckDependencies)\nendef\n$(eval $(call test,nginx-ssl))\n")
            (root / "Makefile").write_text(rules)
            env = dict(os.environ, TMP_DIR=str(root / "tempdir"))
            deps = subprocess.run([str(script), "pkg"], cwd=root, env=env, capture_output=True, check=True).stdout.splitlines()
            self.assertIn(b"libc.so", deps)
            provides = root / "pkginfo/nginx-ssl.provides"
            provides.write_bytes(b"\n".join(deps) + b"\n")
            ok = subprocess.run(["make"], cwd=root, env=env, capture_output=True)
            self.assertEqual(ok.returncode, 0)
            self.assertFalse((root / "pkginfo/nginx-ssl.missing").exists())
            provides.write_bytes(b"\n".join(x for x in deps if x != b"libc.so") + b"\n")
            failed = subprocess.run(["make"], cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(failed.returncode, 2)
            self.assertEqual((root / "pkginfo/nginx-ssl.missing").read_bytes(), b"libc.so\n")
            self.assertIn("package dependency check failed for nginx-ssl: libc.so", mod.summaries(BytesIO(failed.stdout)))

    def test_install_capture_guard_and_original_make_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(mod.install_capture_supported(root, root))
            for name in mod.INSTALL_RULES:
                f = root / name
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(b"unexpected source")
            self.assertFalse(mod.install_capture_supported(root, root))
            self.assertIn("package/flags-install=-j1 V=s", mod.INSTALL_SELECT)
            self.assertNotEqual(mod.INSTALL_SELECT, "-j1")

    def test_install_summaries_allowlisted_packages_and_versions(self):
        approved = {"nginx-ssl", "nginx-ssl-util", "filebrowser", "luci-app-filebrowser"}
        text = (b"PRIVATE SHELL COMMAND\nERROR: unable to select packages:\n"
                b"  nginx-ssl-util-1.4-r1:\n"
                b"    breaks: nginx-ssl-1.21.3-r1[nginx-ssl-util>=1.5-r1]\n"
                b"    satisfies: world[PRIVATE_TOKEN]\n"
                b"  unknown-secret (no such package):\n"
                b"    required by: nginx-ssl[unknown-secret>=12345]\n"
                b"make[2]: *** [PRIVATE_PATH] Error 2\n")
        result = mod.install_summaries(BytesIO(text), approved)
        self.assertIn("APK solver could not select packages", result)
        self.assertIn("APK breaks: nginx-ssl-util; nginx-ssl, nginx-ssl-util>=1.5-r1", result)
        self.assertIn("APK missing package: unclassified package identifier(s)", result)
        self.assertNotIn("PRIVATE", repr(result))
        self.assertNotIn("unknown-secret", repr(result))
        self.assertNotIn("12345", repr(result))

        conflict = b"ERROR: filebrowser-1.6-r1: trying to overwrite /PRIVATE/x owned by luci-app-filebrowser-2-r0.\n"
        self.assertEqual(mod.install_summaries(BytesIO(conflict), approved),
                         ["APK file ownership conflict: filebrowser / luci-app-filebrowser"])
        failure = b"postinst script ./lib/apk/db/filebrowser-1.6-r1.post-install has failed with exit code 4\n"
        self.assertEqual(mod.install_summaries(BytesIO(failure), approved),
                         ["rootfs package post-install script failed: filebrowser; exit code 4"])
        self.assertEqual(mod.install_summaries(BytesIO(b"ERROR: UNTRUSTED signature /PRIVATE\n"), approved),
                         ["APK repository/package signature check failed"])
        self.assertEqual(mod.install_summaries(BytesIO(b"tar: cannot open /PRIVATE: permission denied\n"), approved),
                         ["rootfs file/archive operation failed"])
        self.assertEqual(mod.install_summaries(BytesIO(b"warning: PRIVATE\n"), approved), [])

    def test_install_package_name_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp").mkdir()
            (root / "tmp/.packageinfo").write_bytes(b"Package: libubus\nPackage: nginx-ssl\nPackage: illegal/private\n")
            (root / ".config").write_bytes(b"CONFIG_PACKAGE_nginx-ssl=y\nCONFIG_SECRET=PRIVATE_VALUE\n")
            (root / "tmp/apk_install_list").write_bytes(b"nginx-ssl libubus20260628 unrelated-secret\n")
            self.assertEqual(mod.install_package_names(root), {"nginx-ssl", "libubus", "libubus20260628"})

    @unittest.skipUnless(os.getenv("LEDE_INSTALL_SOURCE"), "set pinned LEDE native stampfile rules")
    def test_native_install_stamp_scoped_log(self):
        src = Path(os.environ["LEDE_INSTALL_SOURCE"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "logs").mkdir()
            (root / "tmp").mkdir()
            (root / "tmp/.build").touch()
            (root / "package").mkdir()
            (root / "staging").mkdir()
            (root / "Makefile").write_text("SHELL=/bin/bash\ninclude $(NATIVE)/include/verbose.mk\n"
                "world:\n\t+$(SUBMAKE) -f Driver -r both\n")
            (root / "Driver").write_text("SHELL=/bin/bash\ninclude $(NATIVE)/include/verbose.mk\n"
                "include $(NATIVE)/include/debug.mk\ninclude $(NATIVE)/include/subdir.mk\n"
                "SCRIPT_DIR:=$(NATIVE)/scripts\nTMP_DIR:=$(CURDIR)/tmp\nSTAGING_DIR:=$(CURDIR)/staging\n"
                "MAKE:=$(MAKE) -f Driver\npackage/flags-install:= -j1\n"
                "$(eval $(call stampfile,package,package,install,,))\n"
                "both: other $(package/stamp-install)\nother:\n\t@echo OTHER-PRIVATE\n"
                "package/install:\n\t@echo PRIVATE-PACKAGE-STDOUT\n"
                "\t@echo PRIVATE-PACKAGE-STDERR >&2\n"
                "\t@echo 'ERROR: unable to select packages:' >&2\n\t@exit 7\n")
            result = subprocess.run(["make", "-j4", "NATIVE=" + str(src), "BUILD_LOG_DIR=" + str(root / "logs"),
                                     mod.INSTALL_SELECT, "world"], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b"PRIVATE-", result.stdout)
            with (root / "logs" / mod.INSTALL_REL).open("rb") as stream:
                raw = stream.read()
                self.assertIn(b"PRIVATE-PACKAGE-STDOUT", raw)
                self.assertIn(b"PRIVATE-PACKAGE-STDERR", raw)
                self.assertIn(b"Error 7", raw)
                self.assertNotIn(b"OTHER-PRIVATE", raw)
                self.assertEqual(mod.install_summaries(stream, set()), ["APK solver could not select packages"])
            self.assertFalse((root / "staging/stamp/.package_install").exists())

    @unittest.skipUnless(os.getenv("LEDE_PACKAGE_INSTALL_SOURCE"), "set pinned package/install source")
    def test_actual_install_guard_and_modified_source_rejected(self):
        src = Path(os.environ["LEDE_PACKAGE_INSTALL_SOURCE"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in mod.INSTALL_RULES:
                dest = root / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                source = src / ("package.Makefile" if name == "package/Makefile" else dest.name)
                dest.write_bytes(source.read_bytes())
            self.assertTrue(mod.install_capture_supported(root, root))
            self.assertFalse(mod.install_capture_supported(root, root / "unsafe path"))
            f = root / "package/Makefile"
            f.write_bytes(f.read_bytes() + b"# changed\n")
            self.assertFalse(mod.install_capture_supported(root, root))

    @unittest.skipUnless(os.getenv("LEDE_APK_INSTALL_FIXTURES"), "set actual APK solver log fixture directory")
    def test_actual_apk_install_log_replay(self):
        root = Path(os.environ["LEDE_APK_INSTALL_FIXTURES"])
        names = {"nginx-ssl", "nginx-ssl-util", "filebrowser", "luci-app-filebrowser"}
        for filename, expected in (
            ("repo2-1.4-r1/install.log", "APK breaks: nginx-ssl-util; nginx-ssl, nginx-ssl-util>=1.5-r1"),
            ("repo2-2-r0/install.log", "APK breaks: nginx-ssl-util; nginx-ssl, nginx-ssl-util<2"),
            ("ownership-repo/install.log", "APK file ownership conflict: luci-app-filebrowser / filebrowser"),
        ):
            with (root / filename).open("rb") as stream:
                result = mod.install_summaries(stream, names)
            self.assertIn(expected, result)
            self.assertNotIn("fixture.conf", repr(result))
        with (root / "repo2-1.6-r16/install.log").open("rb") as stream:
            self.assertEqual(mod.install_summaries(stream, names), [])

    def test_bad_jobs(self):
        with self.assertRaises(ValueError), patch.object(mod.subprocess, "run") as run:
            mod.main("4 V=s")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
