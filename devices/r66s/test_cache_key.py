import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("r66s_cache", Path(__file__).with_name("cache-key.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class DeviceCache(unittest.TestCase):
    def test_external_diagnostic_edit_does_not_change_exact_key(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td)
            r = project / "openwrt"
            r.mkdir()
            subprocess.run(["git", "init", "-q", str(r)], check=True)
            subprocess.run(["git", "-C", str(r), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                            "commit", "--allow-empty", "-qm", "test"], check=True)
            (r / ".config").write_text('CONFIG_CCACHE=y\nCONFIG_CCACHE_DIR=""\nCONFIG_TARGET_rockchip=y\n'
                                       'CONFIG_TARGET_rockchip_armv8=y\nCONFIG_TARGET_ARCH_PACKAGES="aarch64_generic"\n'
                                       'CONFIG_TARGET_rockchip_armv8_DEVICE_fastrhino_r66s=y\n')
            (r / "dl").mkdir()
            (r / "dl" / "source.tar").write_bytes(b"fixture")
            diagnostic = project / "devices" / "r66s" / "build-lede.py"
            diagnostic.parent.mkdir(parents=True)
            diagnostic.write_text("logging change A")
            def key():
                return mod.key(r, "lede", "fastrhino_r66s", host="host-one")
            first = key()
            diagnostic.write_text("logging change B")
            self.assertEqual(first, key())
            (r / "source.c").write_text("changed actual source")
            self.assertNotEqual(first, key())

    def test_exact_identity_and_arch(self):
        with tempfile.TemporaryDirectory() as td:
            r = Path(td)
            subprocess.run(["git", "init", "-q", str(r)], check=True)
            subprocess.run(["git", "-C", str(r), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                            "commit", "--allow-empty", "-qm", "test"], check=True)
            (r/"dl").mkdir()
            (r/"dl"/"toolchain.tar").write_bytes(b"one")
            (r/"toolchain").mkdir()
            (r/"toolchain"/"Makefile").write_text("compiler version one")
            common = 'CONFIG_CCACHE=y\nCONFIG_CCACHE_DIR=""\nCONFIG_TARGET_rockchip=y\nCONFIG_TARGET_rockchip_armv8=y\nCONFIG_TARGET_ARCH_PACKAGES="aarch64_generic"\n'
            def configure(profile):
                (r/".config").write_text(common + "CONFIG_TARGET_rockchip_armv8_DEVICE_" + profile + "=y\n")
            configure("fastrhino_r66s")
            def lede(host="host-one"):
                return mod.key(r,"lede","fastrhino_r66s",host=host)
            first = lede()
            self.assertEqual(first, lede())
            self.assertNotEqual(first, lede("host-two"))
            (r/".ccache").mkdir()
            (r/".ccache"/"object").write_bytes(b"cache object")
            self.assertEqual(first, lede())
            (r/"dl"/"toolchain.tar").write_bytes(b"two")
            second = lede()
            self.assertNotEqual(first, second)
            (r/"toolchain"/"Makefile").write_text("compiler version two")
            self.assertNotEqual(second, lede())
            configure("lunzn_fastrhino-r66s")
            self.assertNotEqual(first, mod.key(r,"immortalwrt","lunzn_fastrhino-r66s",host="host-one"))
            with self.assertRaises(ValueError):
                lede()
            with self.assertRaises(ValueError):
                mod.key(r,"lede","x86_64",host="host-one")
