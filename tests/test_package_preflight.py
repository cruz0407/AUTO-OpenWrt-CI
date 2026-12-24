"""Run natively: OPENWRT_TEST_ROOT=/path/to/lede-or-immortalwrt python3 -m unittest discover -s tests."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "compile_script/package-preflight.py"
ROOT = os.environ.get("OPENWRT_TEST_ROOT")


class ImageChecks(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_check(self, *args):
        return subprocess.run([sys.executable, SCRIPT, *args], cwd=self.root,
                              capture_output=True, text=True)

    def test_manifest_exact_names_and_all_images(self):
        a, b = self.root / "a.manifest", self.root / "b.manifest"
        a.write_text("dockerlike - 1.2\nluci-app-nikki - 2\n")
        self.assertEqual(self.run_check("manifest", a).returncode, 0)
        self.assertEqual(self.run_check("manifest", a, "--require", "luci-app-nikki").returncode, 0)
        self.assertNotEqual(self.run_check("manifest", a, "--require", "missing").returncode, 0)
        for bad in ("docker", "dockerd", "luci-lib-docker", "luci-i18n-dockerman-zh-cn",
                    "openclash", "luci-app-openclash", "luci-i18n-openclash-zh-cn"):
            b.write_text(f"{bad} - 1\n")
            ret = self.run_check("manifest", a, b)
            self.assertNotEqual(ret.returncode, 0)
            self.assertIn(bad, ret.stderr)
        b.write_text("")
        self.assertNotEqual(self.run_check("manifest", b).returncode, 0)

    def test_repo_paths_and_policy(self):
        for platform in ("lede", "immortalwrt"):
            config = (REPO / f"configs/x86_64-{platform}.config").read_text()
            for name in ("docker", "dockerd", "luci-app-dockerman", "containerd", "runc", "tini"):
                self.assertNotIn(f"CONFIG_PACKAGE_{name}=y\n", config)
        workflow = (REPO / ".github/workflows/build-multi-platform.yml").read_text()
        for a, b in zip(("DIY_P3", "make defconfig", "package-preflight.py check",
                         "make download", "Compile tools", "package-preflight.py manifest"),
                        ("make defconfig", "package-preflight.py check", "make download",
                         "Compile tools", "package-preflight.py manifest", "Upload firmware")):
            self.assertLess(workflow.index(a), workflow.index(b))
        for proxy in ("luci-app-clashoo", "luci-app-fchomo", "luci-app-nikki", "mihomo",
                      "clashoo", "nikki", "luci-i18n-clashoo-zh-cn", "luci-i18n-fchomo-zh-cn"):
            self.assertEqual(sum(proxy in line.split() for line in workflow.splitlines()
                                 if "--require " in line), 2, proxy)
        # CI retains host Docker; OCI cache uploads now use host-side ORAS.
        self.assertIn("docker images", workflow)
        self.assertIn("oras login ghcr.io", workflow)
        self.assertIn("ci-cache.py save", workflow)
        self.assertIn('["oras", "push"', (REPO/"compile_script/ci-cache.py").read_text())

    @unittest.skipUnless(ROOT, "set OPENWRT_TEST_ROOT to exercise a real branch metadata parser and packager")
    def test_native_parser_and_gate(self):
        tree = Path(ROOT).resolve()
        for name in ("scripts", "include"):
            (self.root / name).symlink_to(tree / name, target_is_directory=True)
        (self.root / "tmp").mkdir()
        meta = self.root / "tmp/.packageinfo"
        cfg = self.root / ".config"
        intent = self.root / "requested"
        def pkg(name, depends="", provides=""):
            return (f"Source-Makefile: package/feeds/example/{name}/Makefile\nPackage: {name}\n"
                    + (f"Depends: {depends}\n" if depends else "")
                    + (f"Provides: {provides}\n" if provides else "") + "\n")
        intent.write_text("CONFIG_PACKAGE_luci-theme-material3=y\n")
        cfg.write_text("CONFIG_PACKAGE_dashboard=y\nCONFIG_PACKAGE_backend-x=y\nCONFIG_ON=y\n")
        base = pkg("backend-x", provides="@default-backend")
        dead = pkg("unselected", depends="+not-found")
        meta.write_text(base + dead + pkg("dashboard", "+default-backend +cgroupfs-mount"))
        def run(*more):
            return self.run_check("check", "--intent", intent, "--require", "dashboard", *more)
        bad = run()
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("missing dependency cgroupfs-mount", bad.stderr)
        self.assertNotIn("missing dependency not-found", bad.stderr)
        meta.write_text(base + dead + pkg("dashboard",
            "+default-backend +@KERNEL_CGROUPS +OFF:conditional-missing +!ON:not-on"))
        good = run()
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertIn("luci-theme-material3: no active recipe", good.stderr)
        self.assertNotEqual(run("luci-theme-material3").returncode, 0)
        # Both branch-specific make macros must evaluate enabled conditional deps.
        meta.write_text(base + pkg("dashboard", "+(ON||OFF):cgroupfs-mount"))
        self.assertIn("missing dependency cgroupfs-mount", run().stderr)
        meta.write_text(base + pkg("dashboard", "+ON:default-backend") + pkg("dockerd"))
        cfg.write_text(cfg.read_text() + "CONFIG_PACKAGE_dockerd=y\n")
        self.assertIn("forbidden target selection: dockerd=y", run().stderr)
        cfg.write_text(cfg.read_text().replace("CONFIG_PACKAGE_dockerd=y",
                                               "CONFIG_PACKAGE_luci-i18n-openclash-zh-cn=m"))
        self.assertIn("forbidden target selection: luci-i18n-openclash-zh-cn=m", run().stderr)


if __name__ == "__main__":
    unittest.main()
