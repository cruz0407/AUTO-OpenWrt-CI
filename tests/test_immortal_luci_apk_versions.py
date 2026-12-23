"""Run: python3 tests/test_immortal_luci_apk_versions.py (optionally set APK)."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

DIY = Path(__file__).resolve().parents[1] / 'diy_part' / 'immortalwrt_diy'
HELPER = DIY / 'fix-luci-apk-versions.py'
CASES = {
    'package/custom_packages/luci-lib-docker/collections/luci-lib-docker/Makefile':
        ('v0.3.4', '0.3.4'),
    'feeds/kenzo/luci-theme-design/Makefile': ('5.8.0-20240106', '5.8.0.20240106'),
}


class ApkPackaging(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def write(self, name, content):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode())
        return p

    def invoke(self, *cmd, check=True):
        return subprocess.run(cmd or (sys.executable, HELPER), cwd=self.root,
                              check=check, capture_output=True)

    def test_workflow_hook_and_idempotence(self):
        self.write('feeds/packages/lang/golang/golang-package.mk', 'GOTOOLCHAIN=local\n')
        self.write('package/base-files/files/bin/config_generate', '192.168.1.1\n')
        self.write('target/linux/x86/Makefile', 'KERNEL_PATCHVER:=6.12\n')
        self.write('.config', 'CONFIG_LINUX_6_12=y\n')
        def body(ver):
            return f'PKG_VERSION:={ver}\r\n# Do not touch PKG_VERSION:={ver}\r\n'
        for name, (old, _) in CASES.items():
            self.write(name, body(old))
        self.invoke('bash', DIY / 'diy-part2.sh')
        for name, (old, new) in CASES.items():
            output=(self.root / name).read_bytes()
            self.assertEqual(output, body(old).replace(old, new, 1).encode())
        before = {n:(self.root/n).stat().st_mtime_ns for n in CASES}
        self.invoke()
        self.assertEqual(before, {n:(self.root/n).stat().st_mtime_ns for n in CASES})

    def test_unrelated_future_and_absent(self):
        other=self.write('feeds/other/luci-theme-design/Makefile','PKG_VERSION:=5.8.0-20240106\n')
        future=self.write(next(iter(CASES)), 'PKG_VERSION:=1.2.3\n')
        self.invoke()
        self.assertEqual(future.read_text(), 'PKG_VERSION:=1.2.3\n')
        self.assertEqual(other.read_text(), 'PKG_VERSION:=5.8.0-20240106\n')

    def test_duplicate_is_rejected(self):
        name, (old, _) = next(iter(CASES.items()))
        duplicate=f'PKG_VERSION:={old}\n' * 2
        recipe=self.write(name, duplicate)
        self.assertNotEqual(self.invoke(check=False).returncode, 0)
        self.assertEqual(recipe.read_text(), duplicate)

    @unittest.skipUnless(os.environ.get('APK'), 'set APK to an absolute apk-tools 3 executable')
    def test_real_apk_mkpkg(self):
        apk=os.environ['APK']
        for name,(old,new) in CASES.items():
            recipe=self.write(name, f'PKG_VERSION:={old}\n')
            target=recipe.parent.name
            def pack():
                version=recipe.read_text().strip().split(':=',1)[1]+'-r1'
                return self.invoke(apk,'mkpkg','--info',f'name:{target}','--info',
                                   f'version:{version}','--info','arch:noarch','--info',
                                   'description:metadata test','--output',
                                   str(self.root/f'{target}.apk'),check=False)
            rejected=pack()
            self.assertNotEqual(rejected.returncode,0)
            self.assertIn(b'package version is invalid', rejected.stderr)
            self.invoke()
            self.assertEqual(recipe.read_text(), f'PKG_VERSION:={new}\n')
            accepted=pack()
            self.assertEqual(accepted.returncode,0,accepted.stderr)
            self.assertGreater((self.root/f'{target}.apk').stat().st_size,0)


if __name__=='__main__':
    unittest.main(verbosity=2)
