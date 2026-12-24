#!/usr/bin/env python3
"""Use actual push objects and the production shell entrypoint; no GitHub/API stub."""
import json
import os
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

ENTRY = Path(__file__).resolve().parents[1] / "compile_script/platforms.sh"
BOTH = ["lede", "immortalwrt"]


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "user.name", "Fixture")
        self.base = self.add("README.md")

    def git(self, *args):
        return sp.check_output(["git", *args], cwd=self.root, text=True).strip()

    def add(self, path):
        f = self.root/path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(path + str(len(list(self.root.iterdir()))))
        return self.commit()

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def select(self, before, after, event="push"):
        out = self.root/".git"/"job-output"
        out.write_text("")
        sp.run(["bash", ENTRY], check=True, cwd=self.root, capture_output=True,
               env=dict(os.environ, GITHUB_EVENT_NAME=event, PUSH_BEFORE=before, GITHUB_SHA=after, GITHUB_OUTPUT=str(out)))
        result = dict(row.split("=", 1) for row in out.read_text().splitlines())
        matrix = json.loads(result["matrix"])["include"]
        self.assertEqual(result["has_work"], "true" if matrix else "false")
        for row in matrix:
            self.assertEqual(row["platform"],row["value"]["PLATFORM"])
            self.assertEqual(row["config_name"],row["value"]["CONFIG_NAME"])
            for key in ("CONFIG_FILE", "DIY_P1", "DIY_P2", "DIY_P3", "DEPENDENCE", "SEED_CONFIG"):
                self.assertTrue((ENTRY.parents[1]/row["value"][key]).is_file())
        return [r["platform"] for r in matrix]

    def test_single_and_multi_commit(self):
        a = self.add("configs/seed/immortalwrt_seed.config")
        b = self.add("diy_part/lede_dependence")
        self.assertEqual(self.select(self.base,a), ["immortalwrt"])
        self.assertEqual(self.select(a,b), ["lede"])
        self.assertEqual(self.select(self.base,b), BOTH)

    def test_deletion_and_cross_rename(self):
        f = "diy_part/immortalwrt_diy/weird\nname"
        a = self.add(f)
        dest = self.root/"diy_part/lede_diy/file"
        dest.parent.mkdir()
        (self.root/f).rename(dest)
        b = self.commit()
        self.assertEqual(self.select(a,b), BOTH)
        dest.unlink()
        self.assertEqual(self.select(b,self.commit()), ["lede"])

    def test_fallbacks_and_docs(self):
        doc = self.add("README-en.md")
        self.assertEqual(self.select(self.base,doc), [])
        for p in ("files/README.md","new-build-input", "diy_part/custom_feeds_and_packages.sh", "compile_script/foo"):
            prior = self.git("rev-parse", "HEAD")
            self.assertEqual(self.select(prior,self.add(p)), BOTH)
        for e in ("schedule","workflow_dispatch", "unknown"):
            self.assertEqual(self.select(self.base,doc,e), BOTH)
        for before,after in [("0"*40,doc),("1"*40,doc),(doc,self.base),("bad",doc)]:
            self.assertEqual(self.select(before,after), BOTH)

if __name__ == "__main__":
    unittest.main()
