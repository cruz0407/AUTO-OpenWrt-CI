import importlib.util
from pathlib import Path
import tempfile
import unittest


HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


setup = load("setup")
defaults = load("default-argon")


class Themes(unittest.TestCase):
    def fixture(self, root):
        for name, rel in defaults.THEMES.items():
            feed = root / "feeds/kenzo" / ("luci-theme-" + name)
            script = feed / rel
            script.parent.mkdir(parents=True)
            script.write_bytes(b"#!/bin/sh\n" + defaults.LINES[name] + b"# keep existing registration\n")
            link = root / "package/feeds/kenzo" / ("luci-theme-" + name)
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(feed)
        theme = root / "feeds/kenzo/luci-theme-ifit"
        (theme / "Makefile").write_bytes(b"PKG_VERSION:=2.0.0\n")
        templates = theme / "files/templates"
        templates.mkdir()
        for name in setup.TEMPLATES:
            (templates/name).write_bytes(b"<%\n" + setup.ANCHOR + b"local tree = disp.node()\n%>\n")
        (templates/"sysauth.htm").write_bytes(b'<%+header_login%>\n<form action="<%=pcdata(luci.http.getenv("REQUEST_URI"))%>">')
        base = root / defaults.BASE
        base.parent.mkdir(parents=True)
        base.write_bytes(b"config core main\n\toption mediaurlbase /luci-static/bootstrap\n")
        return theme

    def test_factory_and_local_adapter(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = self.fixture(root)
            setup.patch(root)
            defaults.patch(root)
            first = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
            setup.patch(root)
            defaults.patch(root)
            self.assertEqual(first, {p: p.read_bytes() for p in root.rglob("*") if p.is_file()})
            self.assertIn(b"mediaurlbase /luci-static/argon", (root/defaults.BASE).read_bytes())
            for name, rel in defaults.THEMES.items():
                script = root / "feeds/kenzo" / ("luci-theme-" + name) / rel
                self.assertNotIn(b"luci.main.mediaurlbase", script.read_bytes())
                self.assertIn(b"# keep existing registration", script.read_bytes())
            for name in setup.TEMPLATES:
                self.assertIn(setup.ADAPTER, (theme/"files/templates"/name).read_bytes())
            login = (theme/"files/templates/sysauth.htm").read_bytes()
            self.assertIn(b'form method="post"', login)
            self.assertIn(b'themes/ifit/header_login', login)

    def test_unknown_recipe_structure_fails_without_template_writes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            theme = self.fixture(root)
            path = theme/"files/templates/header_login.htm"
            path.write_bytes(b"unknown updated template")
            header = theme/"files/templates/header.htm"
            old = header.read_bytes()
            with self.assertRaises(ValueError):
                setup.patch(root)
            self.assertEqual(header.read_bytes(), old)
            base = root/defaults.BASE
            old = base.read_bytes()
            glass = root/"feeds/kenzo/luci-theme-glass"/defaults.THEMES["glass"]
            glass.write_bytes(b"uci set luci.main.mediaurlbase=/unknown\n")
            with self.assertRaises(ValueError):
                defaults.patch(root)
            self.assertEqual(base.read_bytes(), old)
