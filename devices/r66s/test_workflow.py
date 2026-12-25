import importlib.util
from pathlib import Path
import re
import unittest
import yaml


ROOT = Path(__file__).resolve().parents[2]


class Workflow(unittest.TestCase):
    def test_release_and_matrix(self):
        wf = yaml.load((ROOT/".github/workflows/build-r66s.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertTrue({"push","schedule","workflow_dispatch"} <= wf["on"].keys())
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
