"""R66S-only APK ownership regression on actual LEDE feed payloads."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
REPAIR = ROOT / "diy_part/immortalwrt_diy/fix-file-ownership.py"
NGINX_FIX = ROOT / "devices/r66s/fix-nginx-apk-depends.py"
PATHS = {
    "filebrowser": "feeds/kenzo/filebrowser",
    "luci-app-filebrowser": "feeds/kenzo/luci-app-filebrowser",
    "zerotier": "feeds/packages/net/zerotier",
    "luci-app-zerotier": "feeds/lienol/other/lean/luci-app-zerotier",
}
NATIVE_ZT = "feeds/luci/applications/luci-app-zerotier"
COLLISIONS = {"etc/config/filebrowser", "etc/init.d/filebrowser", "etc/init.d/zerotier"}


def run(args, *, cwd=None, check=True):
    return subprocess.run([str(x) for x in args], cwd=cwd, check=check,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def stage_backend(src, name, dest, temp):
    """Run the exact upstream install stanza, substituting only built executables."""
    stanza = (src / "Makefile").read_text().split(f"define Package/{name}/install\n")[1].split("\nendef")[0]
    stanza = stanza.replace("ifeq ($(CONFIG_ZEROTIER_ENABLE_SELFTEST),y)\n\t$(INSTALL_BIN) $(PKG_BUILD_DIR)/zerotier-selftest $(1)/usr/bin/\nendif\n", "")
    compiled = temp / "compiled"
    compiled.mkdir(exist_ok=True)
    (compiled / "zerotier-one").write_bytes(b"compiled executable fixture")
    m = temp / "stage.mk"
    m.write_text("\n".join(["INSTALL_DIR=install -d", "INSTALL_BIN=install -m755",
                             "INSTALL_CONF=install -m600", "CP=cp -a", "LN=ln -sf",
                             "CURDIR=" + str(src), "PKG_BUILD_DIR=" + str(compiled),
                             "define GoPackage/Package/Install/Bin",
                             "\tmkdir -p $(1)/usr/bin; touch $(1)/usr/bin/filebrowser",
                             "endef", "define stage", stanza, "endef",
                             "all:", "\t$(call stage," + str(dest) + ")", ""]))
    dest.mkdir()
    run(["make", "--no-print-directory", "-f", m], cwd=src)


def stage(tree, dest, temp, paths):
    dest.mkdir()
    for name, source in paths.items():
        src = tree / source
        if name in ("filebrowser", "zerotier"):
            stage_backend(src, name, dest / name, temp)
        else:
            # Exact native LuCI root payload (compiled/minified UI assets excluded).
            shutil.copytree(src / "root", dest / name, symlinks=True)


def collisions(dest):
    owners = {}
    for name in PATHS:
        path = dest / name
        for item in path.rglob("*"):
            if item.is_file() or item.is_symlink():
                owners.setdefault(item.relative_to(path).as_posix(), []).append(name)
    return {path for path, packages in owners.items() if len(packages) > 1}


class LedeOwnership(unittest.TestCase):
    def test_repair_in_existing_r66s_only_hook(self):
        workflow = (ROOT / ".github/workflows/build-r66s.yml").read_text()
        # No shared x86 workflow entrypoint is altered.
        self.assertIn('elif [[ "$DISTRO" == lede ]]; then\n            python3 ../devices/r66s/fix-nginx-apk-depends.py', workflow)
        self.assertLess(workflow.index("fix-nginx-apk-depends.py"), workflow.index("make defconfig"))
        self.assertIn("OWNERSHIP_REPAIR", NGINX_FIX.read_text())
        self.assertIn('str(helper), "verify"', (ROOT / "devices/r66s/build-lede.py").read_text())

    @unittest.skipUnless(os.getenv("LEDE_OWNERSHIP_SOURCES") and os.getenv("LEDE_APK_BIN"),
                         "set as-of LEDE feed payloads and pinned apk tool")
    def test_native_ownership_with_signed_repo(self):
        source = Path(os.environ["LEDE_OWNERSHIP_SOURCES"])
        apk = os.environ["LEDE_APK_BIN"]
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            tree = t / "openwrt"
            shutil.copytree(source / "feeds", tree / "feeds")
            # Feed source names are those actually selected by #13.
            for name, path in PATHS.items():
                feed = path.split("/")[1]
                link = tree / "package/feeds" / feed / name
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(os.path.relpath(tree / path, link.parent))
            (tree / "tmp/info").mkdir(parents=True)
            old, new = t / "old", t / "new"
            stage(tree, old, t, PATHS)
            self.assertEqual(collisions(old), COLLISIONS)
            # Run the actual R66S LEDE entrypoint twice (idempotence).
            run([sys.executable, NGINX_FIX], cwd=tree)
            run([sys.executable, NGINX_FIX], cwd=tree)
            paths = dict(PATHS, **{"luci-app-zerotier": NATIVE_ZT})
            # Use the exact LEDE Perl metadata parser, with selected metadata
            # fixture representing the native post-defconfig source mapping.
            (tree / "scripts").mkdir()
            shutil.copyfile(source / "scripts/metadata.pm", tree / "scripts/metadata.pm")
            records = []
            for name, path in paths.items():
                feed = path.split("/")[1]
                records += [f"Source-Makefile: package/feeds/{feed}/{name}/Makefile", f"Package: {name}", ""]
            metadata = tree / "tmp/.packageinfo"
            metadata.write_text(chr(10).join(records) + chr(10))
            selected = list(paths) + ["luci-i18n-filebrowser-zh-cn", "luci-i18n-zerotier-zh-cn"]
            (tree / ".config").write_text("CONFIG_USE_APK=y" + chr(10) +
                                          chr(10).join("CONFIG_PACKAGE_" + n + "=y" for n in selected) + chr(10))
            run([sys.executable, REPAIR, "verify"], cwd=tree)
            bad = records.copy()
            bad = [x.replace("package/feeds/luci/luci-app-zerotier", "feeds/lienol/other/lean/luci-app-zerotier") for x in bad]
            metadata.write_text(chr(10).join(bad) + chr(10))
            self.assertNotEqual(run([sys.executable, REPAIR, "verify"], cwd=tree, check=False).returncode, 0)
            metadata.write_text(chr(10).join(records) + chr(10))
            stage(tree, new, t, paths)
            self.assertEqual(collisions(new), set())
            self.assertTrue((new / "filebrowser/usr/bin/filebrowser").is_file())
            self.assertTrue((new / "zerotier/usr/bin/zerotier-one").is_file())
            self.assertFalse((new / "filebrowser/etc/init.d/filebrowser").exists())
            self.assertFalse((new / "luci-app-zerotier/etc/init.d/zerotier").exists())
            self.assertIn("PKG_RELEASE:=2", (tree / PATHS["filebrowser"] / "Makefile").read_text())
            self.assertIn("PKG_RELEASE:=2", (tree / PATHS["luci-app-filebrowser"] / "Makefile").read_text())
            fb = new / "luci-app-filebrowser/etc/config/filebrowser"
            self.assertEqual(fb.stat().st_mode & 0o777, 0o600)
            self.assertIn("option password ''", fb.read_text())
            self.assertNotIn("option password 'admin'", fb.read_text())
            self.assertIn("/usr/bin/filebrowser", (new / "luci-app-filebrowser/etc/init.d/filebrowser").read_text())
            # Fresh native ZeroTier schema matches backend; the old Lienol UCI
            # schema is NOT automatically migrated during sysupgrade.
            zt_config = (new / "zerotier/etc/config/zerotier").read_text()
            zt_init = (new / "zerotier/etc/init.d/zerotier").read_text()
            self.assertIn("global", zt_config)
            self.assertIn("network", zt_config)
            self.assertIn("config_foreach join_network network", zt_init)
            view = next((tree / NATIVE_ZT / "htdocs").rglob("config.js")).read_text()
            self.assertIn("global", view)
            self.assertIn("network", view)

            # Real APK 3.0.5 maker + signed local index + rootless install.
            # The native LuCI test version is a public git-derived, valid
            # fixture; actual shallow feed version is generated by luci.mk.
            keys = t / "keys"
            keys.mkdir()
            private, public = t / "test-private.pem", keys / "test-public.pem"
            run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", private])
            public.write_bytes(run(["openssl", "ec", "-in", private, "-pubout"]).stdout)
            versions = (
                {"filebrowser": "2.63.23-r1", "luci-app-filebrowser": "1.0-r1",
                 "zerotier": "1.16.2-r1", "luci-app-zerotier": "1.0-r21"},
                {"filebrowser": "2.63.23-r2", "luci-app-filebrowser": "1.0-r2",
                 "zerotier": "1.16.2-r1", "luci-app-zerotier": "26.307.08703~f784ce1"},
            )
            for payload, version in zip((old, new), versions):
                repo = t / (payload.name + "-repo")
                repo.mkdir()
                files = []
                for name in PATHS:
                    out = repo / (name + "-" + version[name] + ".apk")
                    args = [apk, "mkpkg", "--info", "name:" + name, "--info", "version:" + version[name],
                            "--info", "arch:aarch64_generic", "--files", payload / name, "--output", out]
                    if name.startswith("luci-app-"):
                        args += ["--info", "depends:" + name.removeprefix("luci-app-")]
                    run(args)
                    files.append(out)
                index = repo / "packages.adb"
                run([apk, "mkndx", "--root", t, "--keys-dir", keys, "--allow-untrusted",
                     "--sign", private, "--output", index, *files])
                base = t / (payload.name + "-root")
                base.mkdir()
                result = run([apk, "--root", base, "--keys-dir", keys, "--usermode",
                              "--no-logfile", "--preserve-env", "add", "--no-cache", "--initdb",
                              "--no-scripts", "--arch", "aarch64_generic",
                              "--repositories-file", "/dev/null", "--repository", "file://" + str(index), *PATHS], check=False)
                if payload == old:
                    self.assertNotEqual(result.returncode, 0)
                    for path in COLLISIONS:
                        self.assertIn(path.encode(), result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual((base / "etc/config/filebrowser").read_bytes(), fb.read_bytes())
                    self.assertEqual((base / "etc/init.d/zerotier").read_text(), zt_init)
                    self.assertTrue((base / "usr/bin/filebrowser").is_file())
                    self.assertTrue((base / "usr/bin/zerotier-one").is_file())
