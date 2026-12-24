"""Exercise exact feed setup on both targets and the actual UCI first-boot script.
Usage: python3 tests/ghfu_setup_smoke.py /path/to/original/ghfu-checkout /path/to/isolated/uci
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[1]
upstream = Path(sys.argv[1]).resolve()
uci = Path(sys.argv[2]).resolve()
script = repo / "diy_part/ghfu/setup.sh"


def run(*args, cwd=None, env=None, ok=True):
    return subprocess.run([str(a) for a in args], cwd=cwd, env=env, text=True,
                          capture_output=True, check=ok)


with tempfile.TemporaryDirectory() as td:
    t = Path(td)
    for platform in ("lede", "immortalwrt"):
        tree = t / platform
        feed = tree / "feeds/ghfu"
        feed.parent.mkdir(parents=True)
        run("git", "clone", "--shared", upstream, feed)
        links = tree / "package/feeds/ghfu"
        links.mkdir(parents=True)
        (links / "luci-app-ghfu").symlink_to(feed / "luci-app-ghfu")
        run("bash", script, platform, cwd=tree)
        run("bash", script, platform, cwd=tree)
        pkg = feed / "luci-app-ghfu"
        marker = pkg / "root/usr/share/ghfu/platform"
        assert marker.read_text() == platform + "\n"
        assert marker.stat().st_mode & 0o777 == 0o644
        assert (pkg / "luasrc/model/ghfu_policy.lua").read_bytes() == (repo / "diy_part/ghfu/policy.lua").read_bytes()
        assert "PKG_RELEASE:=2" in (pkg / "Makefile").read_text()
        cfg = pkg / "root/etc/config/ghfu"
        assert "option github_repo 'cruz0407/AUTO-OpenWrt-CI'" in cfg.read_text()
        defaults = pkg / "root/etc/uci-defaults/99-ghfu-defaults"
        boot = tree / "boot.sh"
        # Only redirect the flash epoch file; all UCI operations use actual CLI.
        boot.write_text(defaults.read_text().replace("/etc/ghfu_flash_epoch", str(tree / "epoch")))
        for name, input_text, expected_repo, selected in (
            ("fresh", cfg.read_text(), "cruz0407/AUTO-OpenWrt-CI", ""),
            ("old-shipped", "config ghfu 'main'\n option github_repo 'smallprogram/OpenWrtAction'\n option repo 'cruz0407/AUTO-OpenWrt-CI'\n option selected_release 'old-rootfs.img.gz'\n option keep_config '0'\n", "cruz0407/AUTO-OpenWrt-CI", ""),
            ("explicit-custom", "config ghfu 'main'\n option github_repo 'owner/fork'\n option selected_release 'keep-original'\n option fetch_timeout '60'\n option keep_config '0'\n", "owner/fork", "keep-original"),
            ("empty-field", "config ghfu 'main'\n option github_repo ''\n option selected_release 'old'\n", "cruz0407/AUTO-OpenWrt-CI", ""),
            ("missing-section", "", "cruz0407/AUTO-OpenWrt-CI", ""),
        ):
            case = tree / name
            config, override, delta, binary = [case / p for p in ("config", "override", "delta", "bin")]
            for d in (config, override, delta, binary): d.mkdir(parents=True)
            (config / "ghfu").write_text(input_text)
            shim = binary / "uci"
            shim.write_text(f'#!/bin/sh\nexec "{uci}" -c "{config}" -C "{override}" -t "{delta}" "$@"\n')
            shim.chmod(0o755)
            env = {**os.environ, "PATH": str(binary) + ":" + os.environ["PATH"]}
            for _ in range(2):
                result = run("sh", boot, env=env)
                assert run(shim, "get", "ghfu.main.github_repo").stdout.strip() == expected_repo
                got = run(shim, "-q", "get", "ghfu.main.selected_release", ok=False).stdout.strip()
                assert got == selected, (name, got, selected)
            if name == "explicit-custom":
                assert run(shim, "get", "ghfu.main.keep_config").stdout.strip() == "0"
                assert run(shim, "get", "ghfu.main.fetch_timeout").stdout.strip() == "60"
            if name == "old-shipped":
                assert run(shim, "get", "ghfu.main.keep_config").stdout.strip() == "0"
        # Drift of expected upstream context must not silently continue.
        makefile = pkg / "Makefile"
        makefile.write_text(makefile.read_text().replace("PKG_RELEASE:=2", "PKG_RELEASE:=99"))
        assert run("bash", script, platform, cwd=tree, ok=False).returncode != 0
        print(f"PASS {platform}: real feed setup/marker and idempotence, 5 actual UCI fixtures, upstream drift blocked")
