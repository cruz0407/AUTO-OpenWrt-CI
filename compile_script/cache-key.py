#!/usr/bin/env python3
"""Compute cache identities after DIY, feed install, and make defconfig.

Full build trees require exact source bytes including generated recipe changes;
compiler results may cross feed updates because ccache validates inputs itself.
Only the resulting opaque SHA-256 identifiers are logged.
"""

import argparse
import hashlib
import os
import re
from pathlib import Path
import stat
import shutil
import subprocess

# Build products must never affect their own key. tmp is OpenWrt's generated
# index/metadata directory; its inputs (including package/feeds symlinks) are
# hashed below. Exclusions are root-only, not arbitrary similarly named source
# subdirectories.
GENERATED = {
    ".ccache", ".git", "build_dir", "staging_dir", "dl", "bin", "logs", "tmp",
    ".config.old", ".config.orig", ".config.set", ".prepared",
}
PROJECT_INPUTS = ("configs", "diy_part", "compile_script", "files", ".github/workflows")
COMPILER_INPUTS = ("config", "include", "scripts", "toolchain", "tools", "target/linux", "rules.mk", "Makefile")
DATE_STAMP_FILES = {
    "package/lean/default-settings/files/zzz-default-settings",
    "package/base-files/files/etc/openwrt_release",
}


class Fingerprint:
    def __init__(self):
        self.h = hashlib.sha256()

    def add(self, *fields):
        # Length-framing prevents ambiguous path/field concatenations.
        for field in fields:
            if isinstance(field, str):
                field = os.fsencode(field)
            self.h.update(len(field).to_bytes(8, "big"))
            self.h.update(field)

    def value(self):
        return self.h.hexdigest()


def command(*args, cwd=None, stderr=subprocess.DEVNULL):
    return subprocess.check_output(args, cwd=cwd, env={**os.environ, "LC_ALL": "C"},
                                   stderr=stderr)


def git_head(directory):
    return command("git", "rev-parse", "--verify", "HEAD^{commit}", cwd=directory).strip()


def file_digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.digest()


def walk(fingerprint, root, path, excluded=(), *, base=False):
    relative = str(path.relative_to(root))
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        fingerprint.add("link", relative, os.readlink(path))
        if base and not relative.startswith("package/feeds/"):
            # A non-package feed link (e.g. a target definition supplied by
            # a feed) can affect base compilation. Bind that entire feed tree
            # instead of treating it as an independent application feed.
            resolved = path.resolve()
            if resolved.is_relative_to(root / "feeds"):
                fingerprint.add("base-linked-feed", source_tree(root / "feeds"))
    elif stat.S_ISREG(mode):
        digest = file_digest(path)
        if base and relative in DATE_STAMP_FILES:
            # Only these specific downstream files carry a display-only
            # revision date added by the current DIY scripts. Everything
            # else (including the rest of the revision line) stays bound.
            content = re.sub(rb"(DISTRIB_REVISION='\[)\d{4}/\d{1,2}/\d{1,2}(\] )",
                             rb"\g<1>DATE\g<2>", path.read_bytes())
            digest = hashlib.sha256(content).digest()
        fingerprint.add("file", relative, oct(stat.S_IMODE(mode)), digest)
    elif stat.S_ISDIR(mode):
        fingerprint.add("dir", relative, oct(stat.S_IMODE(mode)))
        # Git metadata includes fetch clocks/config/credentials. Bind only the
        # immutable HEAD of each nested checkout, including every feed.
        if (path / ".git").exists():
            fingerprint.add("git-head", relative, git_head(path))
        for child in sorted(path.iterdir(), key=lambda p: os.fsencode(p.name)):
            if child.name in (".git", "__pycache__") or (path == root and child.name in excluded):
                continue
            # scripts/feeds emits derived indexes and temporary metadata next
            # to each actual checkout, some with timestamps/checkout paths.
            # The corresponding repository contents/HEAD and installed
            # package symlinks, rather than these scan outputs, define inputs.
            if relative == "feeds" and any(
                    child.name.endswith(suffix) and
                    (path / child.name[:-len(suffix)]).is_dir()
                    for suffix in (".tmp", ".index", ".targetindex")):
                continue
            walk(fingerprint, root, child, base=base)
    else:
        raise ValueError(f"Unsupported source-tree object: {relative}")


def selected_tree(root, names):
    result = Fingerprint()
    for name in names:
        path = root / name
        if path.exists() or path.is_symlink():
            walk(result, root, path)
        else:
            result.add("absent", name)
    return result.value()


def source_tree(root, *, base=False):
    result = Fingerprint()
    excluded = GENERATED | {"feeds"} if base else GENERATED
    walk(result, root, root, excluded, base=base)
    return result.value()


def host_identity():
    result = Fingerprint()
    for env in ("ImageOS", "ImageVersion", "RUNNER_OS", "RUNNER_ARCH",
                "PATH", "CC", "CXX", "CFLAGS", "CXXFLAGS", "LDFLAGS",
                "LANG", "LC_ALL", "SOURCE_DATE_EPOCH", "TZ",
                "GCC_EXEC_PREFIX", "COMPILER_PATH", "LIBRARY_PATH", "CPATH",
                "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH", "LD_LIBRARY_PATH", "PKG_CONFIG_PATH"):
        result.add(env, os.environ.get(env, ""))
    result.add("os-release", Path("/etc/os-release").read_bytes())
    result.add("arch", command("uname", "-m"), command("uname", "-r"))
    # All installed packages after full-upgrade, rather than only a partial
    # compiler/library list. Include architecture and exclude removed packages.
    dpkg = command("dpkg-query", "-W", "-f=${db:Status-Abbrev}\t${binary:Package}\t${Architecture}\t${Version}\n")
    installed = sorted(line for line in dpkg.splitlines() if line.startswith(b"ii "))
    if not installed:
        raise ValueError("Cannot fingerprint the installed host package set")
    for line in installed:
        result.add("dpkg", line)
    for args in (("gcc", "-v"), ("gcc", "-dumpmachine"), ("gcc", "-dumpfullversion"),
                 ("g++", "-dumpfullversion"), ("ld", "--version"), ("as", "--version"),
                 ("ldd", "--version"), ("python3", "--version"), ("make", "--version"),
                 ("ccache", "--version")):
        result.add("tool", " ".join(args), command(*args, stderr=subprocess.STDOUT))
        binary = Path(shutil.which(args[0])).resolve(strict=True)
        result.add("tool-bin", str(binary), file_digest(binary))
    return result.value()


def require_config(tree, target):
    config = tree / ".config"
    raw = config.read_bytes()
    lines = raw.splitlines()
    if b"CONFIG_CCACHE=y" not in lines or b'CONFIG_CCACHE_DIR=""' not in lines:
        raise ValueError("make defconfig did not retain the required ccache settings")
    # This workflow currently builds x86/64 on both platforms; protect against
    # an accidental mismatched matrix target. Hash the entire resulting config.
    if target == "x86_64":
        for entry in (b"CONFIG_TARGET_x86=y", b"CONFIG_TARGET_x86_64=y",
                      b'CONFIG_TARGET_ARCH_PACKAGES="x86_64"'):
            if entry not in lines:
                raise ValueError(f"Target/config mismatch for {target}: {entry.decode()}")
    return hashlib.sha256(raw).hexdigest()


def digest_argument(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise argparse.ArgumentTypeError("expected a lowercase SHA-256 digest")
    return value


def keys(tree, project, platform, target, *, base_downloads, full_downloads, host=None):
    base_downloads = digest_argument(base_downloads)
    full_downloads = digest_argument(full_downloads)
    tree = tree.resolve(strict=True)
    project = project.resolve(strict=True)
    cfg = require_config(tree, target)
    host = host if host is not None else host_identity()
    upstream = git_head(tree)
    common = ("schema-ci-cache-v3", platform, target, str(tree), host, upstream, cfg)
    full = Fingerprint()
    project_inputs = selected_tree(project, PROJECT_INPUTS)
    full.add(*common, "full", source_tree(tree), project_inputs, base_downloads, full_downloads)
    base = Fingerprint()
    base.add(*common, "base", source_tree(tree, base=True), project_inputs, base_downloads)
    cc = Fingerprint()
    # No feed/source-date restriction for compiler objects: a content-based
    # compiler check (forced on make invocations) plus ccache's own source,
    # header, flags and preprocessor input validation prevents stale results.
    # Bind toolchain recipes and host/compiler identity even on that cache.
    # Bind the toolchain's downloaded bytes as well as recipes; an altered
    # compiler internal or assembler need not alter the driver executable.
    cc.add(*common, "ccache", selected_tree(tree, COMPILER_INPUTS), base_downloads)
    return full.value(), base.value(), cc.value()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--platform", required=True, choices=("lede", "immortalwrt"))
    p.add_argument("--target", required=True, choices=("x86_64",))
    p.add_argument("--tree", type=Path, required=True)
    p.add_argument("--project", type=Path, required=True)
    p.add_argument("--base-downloads", required=True, type=digest_argument)
    p.add_argument("--full-downloads", required=True, type=digest_argument)
    args = p.parse_args()
    build_key, base_key, ccache_key = keys(
        args.tree, args.project, args.platform, args.target,
        base_downloads=args.base_downloads, full_downloads=args.full_downloads,
    )
    output = f"build_key={build_key}\nbase_key={base_key}\nccache_key={ccache_key}\n"
    print(output, end="")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="ascii") as f:
            f.write(output)


if __name__ == "__main__":
    main()
