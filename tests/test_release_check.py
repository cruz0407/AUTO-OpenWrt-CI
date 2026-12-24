import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

APP = Path(__file__).resolve().parents[1]/"compile_script/release-check.py"


class Check(unittest.TestCase):
    def fixture(self, root, platform):
        prefix = ("openwrt" if platform=="lede" else platform)+"-x86-64-generic"
        efi = prefix+"-squashfs-combined-efi.img.gz"
        payload = b"fixture-image"
        image = dict(type="combined-efi", filesystem="squashfs", name=efi, size=len(payload),
                     sha256=hashlib.sha256(payload).hexdigest())
        profile = {"target":"x86/64","arch_packages":"x86_64",
                   "profiles":{"generic":{"image_prefix":prefix,"images":[image]}}}
        for name in ("config.buildinfo","version.buildinfo","feeds.buildinfo",prefix+".manifest"):
            (root/name).write_text(name)
        (root/efi).write_bytes(payload)
        (root/"profiles.json").write_text(json.dumps(profile))
        self.sums(root)
        return root/efi

    def sums(self, root):
        (root/"sha256sums").write_text("".join(hashlib.sha256(f.read_bytes()).hexdigest()+" *"+f.name+"\n"
                                 for f in sorted(root.iterdir()) if f.name!="sha256sums"))

    def invoke(self, root, platform):
        return subprocess.run([sys.executable, APP, root, platform],capture_output=True).returncode

    def test_exact_inventory_and_profile(self):
        for platform in ("lede","immortalwrt"):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as d:
                root=Path(d)
                image=self.fixture(root,platform)
                self.assertEqual(self.invoke(root,platform),0)
                image.write_bytes(b"other bytes")
                self.assertNotEqual(self.invoke(root,platform),0)
                self.sums(root)
                self.assertNotEqual(self.invoke(root,platform),0)
                self.fixture(root,platform)
                (root/"stale.bin").write_text("stray file")
                self.assertNotEqual(self.invoke(root,platform),0)
                (root/"stale.bin").unlink()
                image.unlink()
                self.assertNotEqual(self.invoke(root,platform),0)
