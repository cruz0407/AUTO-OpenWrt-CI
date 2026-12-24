#!/usr/bin/env python3
"""Check GHFU's exact x86 EFI release contract against the bytes about to be uploaded."""
import argparse
import hashlib
import json
from pathlib import Path
import re


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(root, platform):
    prefix = ("openwrt" if platform == "lede" else "immortalwrt") + "-x86-64-generic"
    if not (root/"sha256sums").is_file() or (root/"sha256sums").is_symlink():
        raise ValueError("missing regular checksum inventory")
    sums = {}
    for line in (root/"sha256sums").read_text(encoding="ascii").splitlines():
        m = re.fullmatch(r"([a-f0-9]{64}) [ *]([a-zA-Z0-9][a-zA-Z0-9._-]*)", line)
        if not m or m[2] in sums:
            raise ValueError("invalid or duplicate sha256sums entry")
        sums[m[2]] = m[1]
    actual = {p.name for p in root.iterdir()}
    efi = prefix + "-squashfs-combined-efi.img.gz"
    if not {"config.buildinfo", "feeds.buildinfo", "version.buildinfo", "profiles.json", prefix+".manifest", efi} <= sums.keys():
        raise ValueError("missing required release asset")
    if actual != set(sums) | {"sha256sums"}:
        raise ValueError("checksum inventory differs from the upload directory")
    for name, expected in sums.items():
        p = root/name
        source = p.resolve()
        # In-tree aliases are allowed only for another checksummed sibling;
        # never dereference a release link into source, keys, or other outputs.
        if (source.parent != root.resolve() or source.name not in sums or
                not source.is_file() or source.stat().st_size == 0 or digest(source) != expected):
            raise ValueError("invalid asset: "+name)
    profile = json.loads((root/"profiles.json").read_text())
    if profile["target"] != "x86/64" or profile["arch_packages"] != "x86_64":
        raise ValueError("wrong target/architecture in profiles.json")
    device = profile["profiles"]["generic"]
    images = [i for i in device["images"] if i["name"] == efi]
    if device["image_prefix"] != prefix or len(images) != 1:
        raise ValueError("wrong profile or missing/duplicate generic EFI image")
    image = images[0]
    if (image["type"] != "combined-efi" or image["filesystem"] != "squashfs" or
            image["sha256"] != sums[efi] or image.get("size", (root/efi).stat().st_size) != (root/efi).stat().st_size):
        raise ValueError("EFI image does not match its profile")
    print(f"Verified {len(sums)} checksummed assets; EFI image: {efi}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root", type=Path)
    ap.add_argument("platform", choices=("lede", "immortalwrt"))
    args = ap.parse_args()
    verify(args.root, args.platform)
