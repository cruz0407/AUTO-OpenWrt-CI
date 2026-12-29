import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

MODULE = Path(__file__).with_name("fix-nginx-apk-depends.py")
spec = importlib.util.spec_from_file_location("fix_nginx_apk", MODULE)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class NginxApkDepends(unittest.TestCase):
    def render(self, declaration, *, apk, pcre, converter=""):
        source = ("comma:=,\nCONFIG_USE_APK:=" + apk +
                  "\nCONFIG_NGINX_PCRE:=" + pcre + "\n" +
                  declaration.decode() + converter +
                  "\nCONTROL:=$(EXTRA_DEPENDS)$(comma) libopenssl3$(comma) libpcre\n"
                  "all:\n\t@printf '%s\\n' '$(EXTRA_DEPENDS)'\n"
                  "\t@printf '%s\\n' '$(call ApkDepends,$(CONTROL))'\n")
        with tempfile.TemporaryDirectory() as temp:
            f = Path(temp) / "recipe.mk"
            f.write_text(source)
            result = subprocess.run(["make", "--no-print-directory", "-f", str(f)], capture_output=True, check=True)
        return result.stdout.decode().splitlines()

    def test_all_variants_preserve_ipk_and_apk_bounds(self):
        for name in mod.UTILS:
            old, new = mod.declarations(name)
            for pcre in ("y", ""):
                with self.subTest(name=name, pcre=pcre):
                    self.assertEqual(self.render(old, apk="", pcre=pcre),
                                     self.render(new, apk="", pcre=pcre))
                    pkg = "nginx-ssl-util"
                    if b"CONFIG_NGINX_PCRE" in name and not pcre:
                        pkg += "-nopcre"
                    self.assertEqual(self.render(new, apk="y", pcre=pcre)[0],
                                     f"{pkg} (>=1.5-1), {pkg} (<2)")
                    self.assertEqual(self.render(old, apk="n", pcre=pcre),
                                     self.render(new, apk="n", pcre=pcre))

    def test_unknown_recipe_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "unexpected nginx recipe"):
            mod.fixed_recipe(b"other upstream recipe")

    def test_workflow_only_lede_r66s_before_config(self):
        root = MODULE.parents[2]
        workflow = (root / ".github/workflows/build-r66s.yml").read_text()
        self.assertEqual(workflow.count("fix-nginx-apk-depends.py"), 1)
        self.assertIn('elif [[ "$DISTRO" == lede ]]; then\n            python3 ../devices/r66s/fix-nginx-apk-depends.py', workflow)
        self.assertLess(workflow.index("fix-nginx-apk-depends.py"), workflow.index("make defconfig"))
        for file in (root / ".github/workflows").glob("*.yml"):
            if file.name != "build-r66s.yml":
                self.assertNotIn("fix-nginx-apk-depends.py", file.read_text())

    @unittest.skipUnless(os.getenv("LEDE_NGINX_RECIPE"), "set pinned LEDE nginx recipe")
    def test_exact_recipe_idempotent_and_other_fields_unchanged(self):
        old = Path(os.environ["LEDE_NGINX_RECIPE"]).read_bytes()
        self.assertEqual(hashlib.sha256(old).hexdigest(), mod.ORIGINAL_SHA256)
        new = mod.fixed_recipe(old)
        self.assertEqual(hashlib.sha256(new).hexdigest(), mod.PATCHED_SHA256)
        self.assertEqual(mod.fixed_recipe(new), new)
        restored = new
        for name in mod.UTILS:
            before, after = mod.declarations(name)
            self.assertEqual(restored.count(after), 1)
            restored = restored.replace(after, before)
        self.assertEqual(restored, old)
        cache_spec = importlib.util.spec_from_file_location("r66s_cache", MODULE.with_name("cache-key.py"))
        cache = importlib.util.module_from_spec(cache_spec)
        cache_spec.loader.exec_module(cache)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                            "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "fixture"], check=True)
            (root / ".config").write_text('CONFIG_CCACHE=y\nCONFIG_CCACHE_DIR=""\nCONFIG_TARGET_rockchip=y\n'
                                          'CONFIG_TARGET_rockchip_armv8=y\nCONFIG_TARGET_ARCH_PACKAGES="aarch64_generic"\n'
                                          'CONFIG_TARGET_rockchip_armv8_DEVICE_fastrhino_r66s=y\n')
            (root / "dl").mkdir()
            (root / "dl/source.tar").write_bytes(b"fixture")
            recipe = root / mod.RECIPE
            recipe.parent.mkdir(parents=True)
            recipe.write_bytes(old)
            previous = cache.key(root, "lede", "fastrhino_r66s", host="fixture")
            recipe.write_bytes(new)
            candidate = cache.key(root, "lede", "fastrhino_r66s", host="fixture")
            self.assertNotEqual(previous, candidate)
            self.assertEqual(candidate, cache.key(root, "lede", "fastrhino_r66s", host="fixture"))

    @unittest.skipUnless(os.getenv("LEDE_PACKAGE_SOURCE") and os.getenv("LEDE_APK_BIN"),
                         "set native OpenWrt packaging and apk-tools fixture")
    def test_actual_apk_converter_and_resolver(self):
        upstream = (Path(os.environ["LEDE_PACKAGE_SOURCE"]) / "package-ipkg.mk").read_text()
        a = upstream.index("define ApkConstraint")
        b = upstream.index("endef", upstream.index("define ApkDepends")) + len("endef")
        converter = upstream[a:b] + "\n"
        apk = os.environ["LEDE_APK_BIN"]
        for name in mod.UTILS:
            old, new = mod.declarations(name)
            for pcre in ("y", ""):
                pkg = "nginx-ssl-util"
                if b"CONFIG_NGINX_PCRE" in name and not pcre:
                    pkg += "-nopcre"
                malformed = self.render(old, apk="y", pcre=pcre, converter=converter)[1]
                valid = self.render(new, apk="y", pcre=pcre, converter=converter)[1]
                self.assertIn(pkg + ">=1.5-1<2", malformed)
                self.assertIn(pkg + ">=1.5-r1", valid.split())
                self.assertIn(pkg + "<2", valid.split())
                self.assertNotIn(">=1.5-1<2", valid)
                # Test the actual archive maker; no install or execution here.
                with tempfile.TemporaryDirectory() as temp:
                    t = Path(temp)
                    f = t / "files"
                    f.mkdir()
                    (f / "marker").write_text("fixture\n")
                    base = [apk, "mkpkg", "--info", "name:nginx-ssl", "--info", "version:1.21.3-r1",
                            "--info", "arch:aarch64_generic", "--files", str(f)]
                    bad = subprocess.run(base + ["--info", "depends:" + malformed, "--output", str(t / "bad.apk")],
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                    self.assertNotEqual(bad.returncode, 0)
                    self.assertIn(b"dependency format is invalid", bad.stdout)
                    good = subprocess.run(base + ["--info", "depends:" + valid, "--output", str(t / "good.apk")],
                                          capture_output=True)
                    self.assertEqual(good.returncode, 0, good.stderr)
                    dumped = subprocess.run([apk, "adbdump", str(t / "good.apk")], capture_output=True, check=True).stdout
                    self.assertIn((pkg + ">=1.5-r1").encode(), dumped)
                    self.assertIn((pkg + "<2").encode(), dumped)
        # Offline, unprivileged, empty isolated roots. All fixtures contain data
        # only; local unsigned packages are allowed solely in these test roots.
        with tempfile.TemporaryDirectory() as temp:
            t = Path(temp)
            for name in ("nginx", "util"):
                (t / name).mkdir()
                (t / name / (name + "-marker")).write_text(name)
            nginx = t / "nginx.apk"
            subprocess.run([apk, "mkpkg", "--info", "name:nginx-ssl", "--info", "version:1.21.3-r1",
                            "--info", "arch:aarch64_generic", "--info", "depends:nginx-ssl-util>=1.5-r1 nginx-ssl-util<2",
                            "--files", str(t / "nginx"), "--output", str(nginx)], capture_output=True, check=True)
            for version, ok in (("1.4-r1", False), ("1.5-r1", True), ("1.6-r16", True), ("2-r0", False)):
                provider = t / (version + ".apk")
                subprocess.run([apk, "mkpkg", "--info", "name:nginx-ssl-util", "--info", "version:" + version,
                                "--info", "arch:aarch64_generic", "--files", str(t / "util"), "--output", str(provider)],
                               capture_output=True, check=True)
                root = t / ("root-" + version)
                root.mkdir()
                result = subprocess.run([apk, "--root", str(root), "--arch", "aarch64_generic", "--usermode",
                                         "--initdb", "--allow-untrusted", "--no-network", "--no-scripts",
                                         "--force-non-repository", "add", str(provider), str(nginx)], capture_output=True)
                self.assertEqual(result.returncode == 0, ok, result.stderr)


if __name__ == "__main__":
    unittest.main()
