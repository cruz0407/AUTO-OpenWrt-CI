"""Actual source payload regression; requires exact upstream recipes and a prepared OpenWrt tree.
Usage: python3 tests/file_ownership_smoke.py EVIDENCE_ROOT [APK_STATIC]
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

evidence = Path(sys.argv[1]).resolve()
tree = evidence / "immortalwrt-test"
apk = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None


def run(*args, cwd=None, ok=True):
    return subprocess.run([str(a) for a in args], cwd=cwd, capture_output=True,
                          text=True, check=ok)


def stage_backend(src, name, dest, temp):
    """Execute the actual linked install stanza, substituting only compiled executables."""
    stanza = (src / "Makefile").read_text().split(f"define Package/{name}/install\n")[1].split("\nendef")[0]
    if name == "zerotier":
        stanza = stanza.replace("ifeq ($(CONFIG_ZEROTIER_ENABLE_SELFTEST),y)\n\t$(INSTALL_BIN) $(PKG_BUILD_DIR)/zerotier-selftest $(1)/usr/bin/\nendif\n", "")
    payload = temp / "compiled"
    payload.mkdir(exist_ok=True)
    (payload / "zerotier-one").write_text("#!/bin/sh\n")
    mk = temp / "stage.mk"
    mk.write_text("\n".join(["INSTALL_DIR=install -d", "INSTALL_BIN=install -m755",
                             "INSTALL_CONF=install -m600", "CP=cp -a", "LN=ln -sf",
                             "CURDIR=" + str(src), "PKG_BUILD_DIR=" + str(payload),
                             "define GoPackage/Package/Install/Bin",
                             "\tmkdir -p $(1)/usr/bin; touch $(1)/usr/bin/filebrowser",
                             "endef", "define stage", stanza, "endef",
                             "all:", "\t$(call stage," + str(dest) + ")", ""]))
    dest.mkdir()
    run("make", "--no-print-directory", "-f", mk, cwd=src)


def stage_luci(src, dest):
    # Same cp -pR root payload as ImmortalWrt luci.mk. No Lua/JS minifier or compilation.
    shutil.copytree(src / "root", dest, symlinks=True)


def owned(path):
    return {p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_symlink() or p.is_file()}


with tempfile.TemporaryDirectory(prefix="file-ownership-") as td:
    temp = Path(td)
    old, new = temp / "old", temp / "new"
    old.mkdir(); new.mkdir()
    zt = tree / "feeds/packages/net/zerotier"
    names = ["filebrowser", "luci-app-filebrowser", "zerotier", "luci-app-zerotier"]
    stage_backend(evidence / "kenzo/filebrowser", names[0], old / names[0], temp)
    stage_luci(evidence / "kenzo/luci-app-filebrowser", old / names[1])
    stage_backend(zt, names[2], old / names[2], temp)
    stage_luci(evidence / "lienol/other/lean/luci-app-zerotier", old / names[3])
    stage_backend(tree / "feeds/kenzo/filebrowser", names[0], new / names[0], temp)
    stage_luci(tree / "feeds/kenzo/luci-app-filebrowser", new / names[1])
    stage_backend(zt, names[2], new / names[2], temp)
    stage_luci(tree / "feeds/luci/applications/luci-app-zerotier", new / names[3])

    def collisions(root):
        owners = {}
        for name in names:
            for path in owned(root / name):
                owners.setdefault(path, []).append(name)
        return {p for p, who in owners.items() if len(who) > 1}

    expected = {"etc/config/filebrowser", "etc/init.d/filebrowser", "etc/init.d/zerotier"}
    assert collisions(old) == expected, collisions(old)
    assert collisions(new) == set(), collisions(new)
    assert "usr/bin/filebrowser" in owned(new / names[0])
    assert {"etc/config/filebrowser", "etc/init.d/filebrowser"} <= owned(new / names[1])
    assert "etc/init.d/zerotier" in owned(new / names[2])
    assert (new / names[1] / "etc/config/filebrowser").stat().st_mode & 0o777 == 0o600
    print("actual install payload collisions before:", sorted(collisions(old)))
    print("actual install payload collisions after:", sorted(collisions(new)))

    if apk:
        versions = ["2.63.23-r2", "1.0-r2", "1.16.2-r2", "1.0-r21"]
        for root in (old, new):
            packages = []
            for name, version in zip(names, versions):
                package = root / (name + ".apk")
                args = [apk, "mkpkg", "--info", f"name:{name}", "--info", f"version:{version}",
                        "--info", "arch:noarch", "--info", "description:ownership fixture",
                        "--files", root / name, "--output", package]
                if name == names[1]:
                    args += ["--info", "depends:filebrowser"]
                if name == names[3]:
                    args += ["--info", "depends:zerotier"]
                run(*args)
                packages.append(package)
            install = root / "rootfs"
            install.mkdir()
            result = run(apk, "--root", install, "--usermode", "--initdb", "--allow-untrusted",
                         "--no-network", "--no-scripts", "--force-non-repository", "add", *packages, ok=False)
            print(root.name, "APK install exit", result.returncode)
            print(result.stdout, result.stderr)
            if root == old:
                assert result.returncode != 0
                assert all(path in result.stderr for path in expected), result.stderr
            else:
                assert result.returncode == 0, result.stderr
                assert (install / "etc/init.d/zerotier").read_bytes() == (new / names[2] / "etc/init.d/zerotier").read_bytes()
                assert (install / "etc/config/filebrowser").read_bytes() == (new / names[1] / "etc/config/filebrowser").read_bytes()
    print("PASS: explicit compatible owners (compiled payload substituted, package scripts not run)")
