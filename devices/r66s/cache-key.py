#!/usr/bin/env python3
"""Exact R66S-only ccache key; never restores a build tree or uses x86 entry points."""
import importlib.util
import os
from pathlib import Path
import sys


def load(name):
    file = Path(__file__).resolve().parents[2] / "compile_script" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cache = load("cache-key")
inputs = load("build-inputs")
BOARD = {"lede": "fastrhino_r66s", "immortalwrt": "lunzn_fastrhino-r66s"}


def key(root, distro, profile, *, host=None):
    root = root.resolve(strict=True)
    if BOARD.get(distro) != profile:
        raise ValueError("unexpected device/platform pairing")
    cfg = (root / ".config").read_bytes()
    lines = cfg.splitlines()
    for line in [b"CONFIG_CCACHE=y", b'CONFIG_CCACHE_DIR=""',
                 b"CONFIG_TARGET_rockchip=y", b"CONFIG_TARGET_rockchip_armv8=y",
                 b'CONFIG_TARGET_ARCH_PACKAGES="aarch64_generic"',
                 ("CONFIG_TARGET_rockchip_armv8_DEVICE_" + profile + "=y").encode()]:
        if lines.count(line) != 1:
            raise ValueError("wrong effective R66S config")
    fingerprint = cache.Fingerprint()
    fingerprint.add("r66s-ccache-v1", distro, profile, str(root),
                    host if host is not None else cache.host_identity(),
                    cache.git_head(root), cfg, cache.source_tree(root),
                    inputs.download_digest(root)[0])
    return fingerprint.value()


if __name__ == "__main__":
    result = key(Path.cwd(), *sys.argv[1:])
    print("key=" + result)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="ascii") as file:
            print("key=" + result, file=file)
