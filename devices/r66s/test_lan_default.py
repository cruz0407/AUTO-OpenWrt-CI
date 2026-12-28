import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
import shutil
import os
import yaml

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("lan_default", HERE / "set-lan-default.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

STATIC = b'\t\t\t\tlan) ipad=${ipaddr:-"192.168.1.1"} ;;'
OTHER = b'\t\t\t\t*) ipad=${ipaddr:-"192.168.$((addr_offset++)).1"} ;;'


class LanDefault(unittest.TestCase):
    def test_scoped_idempotent(self):
        for declaration in (b"local ipad", b"local ipad netm prefix"):
            data = b'other="192.168.1.1"\n' + declaration + b'\ncase "$1" in\n' + STATIC + b'\n' + OTHER + b'\nesac\n'
            with tempfile.TemporaryDirectory() as td:
                path = Path(td) / "config_generate"
                path.write_bytes(data)
                path.chmod(0o755)
                mod.set_lan_default(path)
                expected = data.replace(STATIC, STATIC.replace(b"192.168.1.1", b"192.168.5.3"))
                self.assertEqual(path.read_bytes(), expected)
                self.assertEqual(path.stat().st_mode & 0o777, 0o755)
                mod.set_lan_default(path)
                self.assertEqual(path.read_bytes(), expected)
                action = expected.split(b"case", 1)[1].split(b"esac", 1)[0]
                script = b'addr_offset=8\ncase' + action + b'esac\nprintf "%s" "$ipad"'
                for interface, ip, result in (("lan", "", "192.168.5.3"), ("lan", "10.0.0.5", "10.0.0.5"), ("other", "", "192.168.8.1")):
                    # BusyBox ash supports addr_offset++; Bash does too.
                    out = subprocess.check_output(["bash", "-c", script, "_", interface], env={**os.environ, "ipaddr": ip})
                    self.assertEqual(out.decode(), result)

    def test_unknown_duplicate_and_link_rejected(self):
        for data in (b'# no fallback\n', STATIC + b'\n' + STATIC, STATIC.replace(b"192.168.1.1", b"192.168.2.1"), STATIC + b'\n' + STATIC.replace(b"192.168.1.1", b"192.168.2.1")):
            with tempfile.TemporaryDirectory() as td:
                path = Path(td) / "config_generate"
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    mod.set_lan_default(path)
                self.assertEqual(path.read_bytes(), data)
                link = path.with_name("link")
                link.symlink_to(path)
                with self.assertRaises(ValueError):
                    mod.set_lan_default(link)

    def test_workflow_entry(self):
        wf = yaml.load((HERE.parents[1]/".github/workflows/build-r66s.yml").read_text(), Loader=yaml.BaseLoader)
        run = next(s["run"] for s in wf["jobs"]["firmware"]["steps"] if s.get("name") == "Configure and download device inputs")
        line = "python3 ../devices/r66s/set-lan-default.py"
        self.assertEqual(run.count(line), 1)
        self.assertLess(run.index(line), run.index("./scripts/feeds update -a"))
        self.assertLess(run.index(line), run.index("make defconfig"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            checkout = root / "openwrt"
            config = checkout / mod.CONFIG
            config.parent.mkdir(parents=True)
            config.write_bytes(STATIC + b"\n")
            script = root / "devices/r66s/set-lan-default.py"
            script.parent.mkdir(parents=True)
            shutil.copyfile(HERE / script.name, script)
            subprocess.run(["bash", "-e", "-c", line], cwd=checkout, check=True)
            self.assertIn(b"192.168.5.3", config.read_bytes())
