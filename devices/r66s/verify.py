"""Publish only the exact board's metadata-identified squashfs image."""
import hashlib
import json
import shutil
import sys
from pathlib import Path


def collect(root, profile, out):
    data = json.loads((root / "profiles.json").read_text())
    if profile not in {"fastrhino_r66s", "lunzn_fastrhino-r66s"} or data["target"] != "rockchip/armv8" or data["arch_packages"] != "aarch64_generic":
        raise ValueError("wrong board target")
    device = data["profiles"][profile]
    vendor = "openwrt" if profile == "fastrhino_r66s" else "immortalwrt"
    prefix = f"{vendor}-rockchip-armv8-{profile}"
    if device["image_prefix"] != prefix or profile.replace("_", ",") not in device["supported_devices"]:
        raise ValueError("wrong board identity")
    images = [i for i in device["images"] if i.get("type") == "sysupgrade" and i.get("filesystem") == "squashfs" and i["name"].endswith(".img.gz")]
    if len(images) != 1:
        raise ValueError("expected one board squashfs image")
    image = images[0]
    name = image["name"]
    if Path(name).name != name or name != prefix + "-squashfs-sysupgrade.img.gz":
        raise ValueError("wrong device image name")
    source = root / name
    if source.is_symlink() or not source.is_file() or source.stat().st_size == 0:
        raise ValueError("not a regular image")
    h = hashlib.sha256()
    with source.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    if h.hexdigest() != image["sha256"]:
        raise ValueError("image checksum mismatch")
    out.mkdir()
    shutil.copyfile(source, out / name)
    for file in (prefix + ".manifest", "profiles.json", "config.buildinfo", "feeds.buildinfo", "version.buildinfo"):
        source = root / file
        if source.is_symlink() or not source.is_file() or not source.stat().st_size:
            raise ValueError("missing or unsafe metadata: " + file)
        shutil.copyfile(source, out / file)
    sums = [f"{h.hexdigest()}  {name}"]
    for file in sorted(out.iterdir()):
        if file.name != name:
            sums.append(f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}")
    (out / "sha256sums").write_text("\n".join(sums) + "\n")


if __name__ == "__main__":
    collect(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
