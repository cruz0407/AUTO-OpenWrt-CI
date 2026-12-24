#!/usr/bin/env python3
"""Hash fresh download inputs; stabilize only recipe/archive mtimes for OpenWrt stamps."""
import argparse
import hashlib
import os
from pathlib import Path
import stat
import subprocess

EPOCH = 946684800  # 2000-01-01, earlier than any cached build output
RECIPE_DIRS = ("tools", "toolchain", "package", "target", "include")


def field(h, value):
    h.update(len(value).to_bytes(8, "big"))
    h.update(value)


def download_digest(root):
    dl = root / "dl"
    if not dl.is_dir() or dl.is_symlink():
        raise ValueError("download directory missing or not a real directory")
    h = hashlib.sha256()
    count = 0
    def onerror(error):
        raise error
    for base, dirs, files in os.walk(dl,onerror=onerror):
        dirs.sort()
        files.sort()
        for d in dirs:
            if (Path(base)/d).is_symlink():
                raise ValueError("linked download directory: cold build only")
        for f in files:
            p = Path(base)/f
            before = p.lstat()
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("non-regular download: cold build only")
            b = hashlib.sha256()
            with p.open("rb") as src:
                for chunk in iter(lambda: src.read(1024*1024), b""):
                    b.update(chunk)
            after = p.lstat()
            if (before.st_size,before.st_mtime_ns,before.st_ino) != (after.st_size,after.st_mtime_ns,after.st_ino):
                raise ValueError("download changed while being fingerprinted")
            field(h, os.fsencode(p.relative_to(dl)))
            field(h, b.digest())
            count += 1
    if not count:
        raise ValueError("no downloaded inputs")
    return h.hexdigest(), count


def recipe_files(repo, dirs=()):
    """Versioned / DIY-added recipe source; omit ignored generated state."""
    rows = subprocess.check_output(["git", "-C", str(repo), "ls-files", "-z",
                                    "--cached", "--others", "--exclude-standard", "--", *dirs])
    for raw in rows.split(b"\0"):
        if raw:
            p = repo / os.fsdecode(raw)
            if not p.is_symlink() and p.is_file() and p.resolve().is_relative_to(repo):
                yield p


def normalize(root):
    # This runs ONLY after actual source/config + download hashes have been computed.
    if os.environ.get("CACHE_ALLOWED", "false") != "true":
        raise ValueError("not a cache-eligible CI checkout")
    repo = root.resolve(strict=True)
    groups = [recipe_files(repo, RECIPE_DIRS)]
    feeds = repo/"feeds"
    if feeds.is_dir() and not feeds.is_symlink():
        for entry in sorted(feeds.iterdir()):
            if entry.is_dir() and not entry.is_symlink() and (entry/".git").exists():
                groups.append(recipe_files(entry))
    # Only top-level downloaded archives are prerequisites of .prepared stamps.
    # Never touch unpacked build trees, .config, cache or compilation outputs.
    groups.append(p for p in (repo/"dl").iterdir() if p.is_file() and not p.is_symlink())
    count=0
    for group in groups:
        for p in group:
            os.utime(p,(EPOCH,EPOCH),follow_symlinks=False)
            count+=1
    print(f"Normalized {count} recipe/archive input timestamps; no compilation output touched")


if __name__ == "__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=("downloads","normalize"))
    ap.add_argument("--root",type=Path,default=Path("."))
    args=ap.parse_args()
    if args.mode=="downloads":
        result,count=download_digest(args.root.resolve(strict=True))
        print(f"Hashed {count} freshly downloaded inputs: {result}")
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"],"a",encoding="ascii") as f:
                print("digest="+result,file=f)
    else:
        normalize(args.root)
