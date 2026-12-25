import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from verify import collect


class Verify(unittest.TestCase):
    def test_both_and_mismatch(self):
        for ident in ["fastrhino_r66s", "lunzn_fastrhino-r66s"]:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                prefix = ("openwrt" if ident == "fastrhino_r66s" else "immortalwrt") + "-rockchip-armv8-" + ident
                name = prefix + "-squashfs-sysupgrade.img.gz"
                (root / name).write_bytes(b"sample")
                sha = hashlib.sha256(b"sample").hexdigest()
                image = dict(type="sysupgrade", filesystem="squashfs", name=name, sha256=sha)
                data = dict(target="rockchip/armv8", arch_packages="aarch64_generic", profiles={ident: dict(image_prefix=prefix,supported_devices=[ident.replace("_",",")],images=[image])})
                for f in [prefix + ".manifest","feeds.buildinfo","version.buildinfo","config.buildinfo"]:
                    (root / f).write_text("fixture")
                def write():
                    (root / "profiles.json").write_text(json.dumps(data))
                write()
                collect(root, ident, root / "out")
                self.assertEqual((root / "out" / name).read_bytes(), b"sample")
                image["sha256"] = "0" * 64
                write()
                with self.assertRaises(ValueError):
                    collect(root, ident, root / "bad")
                data["target"] = "x86/64"
                write()
                with self.assertRaises(ValueError):
                    collect(root, ident, root / "wrong")
