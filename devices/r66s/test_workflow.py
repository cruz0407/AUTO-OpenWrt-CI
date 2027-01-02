import importlib.util
import hashlib
import subprocess
import tempfile
from pathlib import Path
import re
import unittest
import yaml


ROOT = Path(__file__).resolve().parents[2]


class Workflow(unittest.TestCase):
    def test_release_and_matrix(self):
        wf = yaml.load((ROOT/".github/workflows/build-r66s.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertTrue({"push","schedule","workflow_dispatch"} <= wf["on"].keys())
        self.assertIn("diy_part/mihomo/**", wf["on"]["push"]["paths"])
        job = wf["jobs"]["firmware"]
        matrix = job["strategy"]["matrix"]["include"]
        self.assertEqual({p["distro"]: p["profile"] for p in matrix},
                         {"lede": "fastrhino_r66s", "immortalwrt": "lunzn_fastrhino-r66s"})
        release = next(s["with"] for s in job["steps"] if "action-gh-release" in s.get("uses",""))
        for p in matrix:
            tag = release["tag_name"].replace("${{ matrix.distro }}", p["distro"])
            self.assertTrue(tag.endswith("-r66s"))
            self.assertIsNone(re.search(r"-(lede|immortalwrt)$", tag))
        self.assertEqual(release["make_latest"], "false")

    def test_x86_planner_isolation(self):
        spec = importlib.util.spec_from_file_location("plan", ROOT/"compile_script/plan-build.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertFalse(mod.affected("devices/r66s/verify.py"))
        self.assertFalse(mod.affected(".github/workflows/build-r66s.yml"))
        self.assertEqual(set(mod.affected("unknown_path")), {"lede","immortalwrt"})

    def test_release_status_asset_never_empty(self):
        wf = yaml.load((ROOT/".github/workflows/build-r66s.yml").read_text(), Loader=yaml.BaseLoader)
        build = next(s["run"] for s in wf["jobs"]["firmware"]["steps"] if s.get("name") == "Build device firmware")
        # Execute the exact publication preparation in the workflow (not a reimplementation).
        start = build.index("cp ../r66s-unavailable.txt ../out/unavailable-luci-options.txt")
        script = build[start:]
        for unavailable in (b"", b"CONFIG_PACKAGE_luci-app-missing=y\nCONFIG_PACKAGE_luci-i18n-missing-zh-cn=y\n"):
            with self.subTest(unavailable=unavailable), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "openwrt").mkdir()
                (root / "out").mkdir()
                (root / "r66s-unavailable.txt").write_bytes(unavailable)
                image = root / "out" / "image.img.gz"
                image.write_bytes(b"image-fixture")
                initial = f"{hashlib.sha256(image.read_bytes()).hexdigest()}  {image.name}\n"
                (root / "out" / "sha256sums").write_text(initial)
                subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], cwd=root / "openwrt", check=True)
                asset = root / "out" / "unavailable-luci-options.txt"
                self.assertEqual(asset.read_bytes(), unavailable or b"No unavailable inherited LuCI options.\n")
                self.assertEqual((root / "r66s-unavailable.txt").read_bytes(), unavailable)
                sums = (root / "out" / "sha256sums").read_text()
                self.assertEqual(sums, initial + f"{hashlib.sha256(asset.read_bytes()).hexdigest()}  {asset.name}\n")
                subprocess.run(["sha256sum", "--check", "--status", "sha256sums"], cwd=root / "out", check=True)
