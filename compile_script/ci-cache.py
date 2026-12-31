#!/usr/bin/env python3
"""Immutable, best-effort GHCR cache for the exact compatible OpenWrt build."""
import argparse
import hashlib
import io
import fnmatch
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import tarfile

SCHEMA = 2
CHUNK = 1024 * 1024 * 1024
HEX = re.compile(r"[0-9a-f]{64}")
TAG = re.compile(r"(full|base)-([0-9a-f]{64})-r([1-9][0-9]*)-a([1-9][0-9]*)")
PUBLIC_LIBRARY = re.compile(r"(zlib|xz|zstd|libpng|bzip2)-[0-9][0-9A-Za-z._+-]*")
TOOLCHAIN = re.compile(r"toolchain-[0-9A-Za-z._+-]+")
TARGET = re.compile(r"target-[0-9A-Za-z._+-]+")
# Never cache target rootfs/staging/bin or top-level signing keys.
# Public library ipkg-install is a compiler's install destination, not a signed IPK.
SECRET_NAMES = (
    "key-build*", "signing_key*", "*.priv", "*.p12", "*.pfx", "*.key",
    ".git", ".ssh", ".gnupg", ".netrc", ".npmrc", ".pypirc", ".aws",
    ".docker", "id_rsa*", "id_ed25519*", "credentials", "credentials.json",
    "*.ipk", "*.apk", "*.img", "*.img.gz", "*.pem", "*.pkcs8", "*.pkcs12",
)
TARGET_ASSEMBLY = (".pkgdir", "apk-*", "ipkg-*", "root-*")
# Exact public CA bundles installed by the upstream LibreSSL install-exec-hook.
# Verified from the SHA-256-pinned OpenWrt source archives, not an arbitrary PEM
# parser or the filename alone. New bytes/versions require a reviewed update.
PUBLIC_CA_PATH = "staging_dir/host/etc/ssl/cert.pem"
PUBLIC_CA_SHA256 = {
    "fb1b6fca7160251b89f2765504b3bfd0d24ffe87d34b7502b370adf27144f499",  # LEDE LibreSSL 3.7.3
    "b1ea0cc9d7678ddaa38e3f45655a6f5f0771328dc464245ef94cc8a93a69a209",  # ImmortalWrt LibreSSL 4.2.1
}

# CMake 4.2.0 (ImmortalWrt 8ad73ba) installs its Windows-only templates
# even on Linux. This exception ONLY allows a base scan to omit the fixed
# public upstream fixture; the generic *.pfx tar exclusion and restoration
# rejection are deliberately unchanged.
CMAKE_PFX_PATH = "staging_dir/host/share/cmake-4.2/Templates/Windows/Windows_TemporaryKey.pfx"
CMAKE_PFX_SOURCE = "dl/cmake-4.2.0.tar.gz"
CMAKE_PFX_MEMBER = "cmake-4.2.0/Templates/Windows/Windows_TemporaryKey.pfx"
CMAKE_PFX_SOURCE_SHA256 = "4104e94657d247c811cb29985405a360b78130b5d51e7f6daceb2447830bd579"

# LEDE 326cb330 builds CMake 3.31.5, which installs the same Windows-only
# template into share/cmake-3.31. Verified against its pinned source archive
# and the actual native CMake-generated install rule. Omit only this file
# on base save; all other PFX names and restore/full checks stay unchanged.
LEDE_CMAKE_PFX_PATH = "staging_dir/host/share/cmake-3.31/Templates/Windows/Windows_TemporaryKey.pfx"
LEDE_CMAKE_PFX_SOURCE = "dl/cmake-3.31.5.tar.gz"
LEDE_CMAKE_PFX_MEMBER = "cmake-3.31.5/Templates/Windows/Windows_TemporaryKey.pfx"
LEDE_CMAKE_PFX_SOURCE_SHA256 = "66fb53a145648be56b46fa9e8ccade3a4d0dfc92e401e52ce76bdad1fea43d27"


def read_single_regular_file(root, path, limit):
    # The path is a fixed, root-relative constant. Check each ancestor
    # without following symlinks and reject hard-linked final files.
    for parent in path.parents:
        if parent != root and root not in parent.parents:
            break
        if not stat.S_ISDIR(parent.lstat().st_mode):
            raise ValueError("unsafe public fixture ancestor")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or not 0 < st.st_size <= limit:
            raise ValueError("unsafe public fixture")
        data = stream.read(limit+1)
        final = os.fstat(stream.fileno())
        if len(data) != st.st_size or final.st_nlink != 1 or final.st_size != st.st_size:
            raise ValueError("unstable public fixture")
        return data


def verified_cmake_pfx_omission(root, relative):
    if relative == CMAKE_PFX_PATH:
        source_name, source_hash, member_name = CMAKE_PFX_SOURCE, CMAKE_PFX_SOURCE_SHA256, CMAKE_PFX_MEMBER
    elif relative == LEDE_CMAKE_PFX_PATH:
        source_name, source_hash, member_name = LEDE_CMAKE_PFX_SOURCE, LEDE_CMAKE_PFX_SOURCE_SHA256, LEDE_CMAKE_PFX_MEMBER
    else:
        return False
    path, source = root / relative, root / source_name
    try:
        # Bound both file inputs; the approved archive is under 12 MiB.
        candidate = read_single_regular_file(root, path, 1024 * 1024)
        # Verify the exact archive bytes, then parse those same bytes in
        # memory. Never extract untrusted paths or report rejected contents.
        source_bytes = read_single_regular_file(root, source, 32 * 1024 * 1024)
        if hashlib.sha256(source_bytes).hexdigest() != source_hash:
            return False
        with tarfile.open(fileobj=io.BytesIO(source_bytes), mode="r:gz") as archive:
            members = [m for m in archive.getmembers() if m.name == member_name]
            if len(members) != 1 or not members[0].isfile() or members[0].size != len(candidate):
                return False
            stream = archive.extractfile(members[0])
            if stream is None:
                return False
            with stream:
                return candidate == stream.read()
    except (OSError, EOFError, ValueError, tarfile.TarError):
        return False


def verified_public_ca(path, relative):
    if relative != PUBLIC_CA_PATH:
        return False
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > 1024 * 1024:
        return False
    return hash_file(path) in PUBLIC_CA_SHA256


def scan_exclusions(root, roots, *, restoring=False, base_save=False):
    """Do not print arbitrary paths, file bytes or hashes of rejected assets."""
    literal = []
    allowed_ca = False
    omitted_cmake_pfx = False
    denied = set()
    classes = set()
    def onerror(exc):
        raise ValueError("cache asset inventory unreadable; refusing archive")
    def excluded(entry):
        return matched(entry, SECRET_NAMES) or entry.lower().endswith(".pem")
    for name in roots:
        staging = name.startswith("staging_dir/")
        for parent, dirs, files in os.walk(root / name, followlinks=False, onerror=onerror):
            for entry in (*dirs, *files):
                if not excluded(entry):
                    continue
                path = Path(parent) / entry
                relative = str(path.relative_to(root))
                if base_save and not restoring and verified_cmake_pfx_omission(root, relative):
                    omitted_cmake_pfx = True
                    continue
                if verified_public_ca(path, relative):
                    allowed_ca = True
                    continue
                st = path.lstat()
                # An excluded regular file with another hard link could have
                # an innocent-looking sibling name elsewhere in the archive.
                # Refuse rather than cache an alias of an excluded asset.
                if stat.S_ISREG(st.st_mode) and st.st_nlink != 1:
                    denied.add("excluded file has hard-link aliases")
                # Keep the original generic patterns, except PEM paths whose
                # exact literal exclusions are required to permit the certified
                # CA bundle. Do not follow symbolic links or allow hard links.
                if entry.lower().endswith(".pem"):
                    literal.append(relative)
                if staging or restoring or (stat.S_ISREG(st.st_mode) and st.st_nlink != 1):
                    area = ("staging" if staging else "build") + ":" + (
                        "hostpkg" if name.endswith("/hostpkg") else "host" if name.endswith("/host")
                        else "toolchain" if "/toolchain-" in name else "library")
                    # Only source-controlled labels; never print a matched entry or its path.
                    pattern = next(("P%02d" % i for i, p in enumerate(SECRET_NAMES, 1)
                                    if fnmatch.fnmatchcase(entry, p)), "PEM-casefold")
                    classes.add(area + ":" + pattern)
                if staging or restoring:
                    if relative == PUBLIC_CA_PATH:
                        denied.add("public CA path failed exact digest/type check")
                    elif entry.lower().endswith(".pem"):
                        denied.add("unapproved PEM")
                    else:
                        denied.add("excluded credential/signing/asset name")
            dirs[:] = [entry for entry in dirs if not excluded(entry)]
    if denied:
        raise ValueError("staged runtime contains excluded asset; cache refused (" +
                         "; ".join(sorted(denied)) + "); classes=" + ",".join(sorted(classes)))
    if allowed_ca:
        print("Verified public LibreSSL CA bundle at fixed host runtime path")
    if omitted_cmake_pfx:
        print("Verified public CMake Windows template omitted from base cache")
    return literal


def matched(name, patterns):
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


def cache_exclusions(root, roots, *, base_save=False):
    # No basename wildcard is relaxed for another path. Enumerate literal
    # disallowed PEM paths (including directories, hidden files, and links).
    pem_paths = scan_exclusions(root, roots, base_save=base_save)

    # Assembly paths are valid names for *host tools* (apk-mkndx for example).
    # Only omit them within the explicitly allowlisted target library roots.
    # Find exact paths so ipkg-install descendants are not accidentally
    # matched by a glob crossing a slash.
    assembly_paths = []
    for name in roots:
        if not name.startswith("build_dir/target-"):
            continue
        for parent, dirs, files in os.walk(root / name, followlinks=False):
            def excluded(entry):
                return entry != "ipkg-install" and matched(entry, TARGET_ASSEMBLY)
            for entry in (*dirs, *files):
                if excluded(entry):
                    assembly_paths.append(str((Path(parent) / entry).relative_to(root)))
            dirs[:] = [entry for entry in dirs if not excluded(entry)]
    # Tar's matching mode applies to subsequent exclude patterns.
    return ([f"--exclude={x}" for x in SECRET_NAMES if x != "*.pem"] +
            ["--anchored", "--no-wildcards"] +
            [f"--exclude={x}" for x in sorted(set(assembly_paths + pem_paths))])



def run(argv, cwd=None, capture=False):
    return subprocess.run(argv, cwd=cwd, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def hash_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for data in iter(lambda: f.read(4 * 1024 * 1024), b""):
            digest.update(data)
    return digest.hexdigest()


def allowed_root(name, kind):
    parts = name.split("/")
    if len(parts) == 2 and parts[0] in ("build_dir", "staging_dir"):
        return (parts[1] == "host" or (kind == "full" and parts[1] == "hostpkg")
                or bool(TOOLCHAIN.fullmatch(parts[1])))
    return (kind == "full" and len(parts) == 3 and parts[0] == "build_dir"
            and bool(TARGET.fullmatch(parts[1])) and bool(PUBLIC_LIBRARY.fullmatch(parts[2])))


def roots_from(root, kind):
    roots = []
    for item in ("build_dir", "staging_dir"):
        parent = root / item
        if not parent.is_dir() or parent.is_symlink():
            continue
        for sub in parent.iterdir():
            if sub.is_symlink() or not sub.is_dir():
                continue
            name = f"{item}/{sub.name}"
            if allowed_root(name, kind):
                roots.append(name)
            elif item == "build_dir" and kind == "full" and TARGET.fullmatch(sub.name):
                roots.extend(f"{name}/{p.name}" for p in sub.iterdir()
                             if p.is_dir() and not p.is_symlink()
                             and allowed_root(f"{name}/{p.name}", kind))
    return sorted(roots)


def checked_roots(roots, kind):
    if (not isinstance(roots, list) or not roots or
            any(not isinstance(r, str) or not allowed_root(r, kind) for r in roots)
            or roots != sorted(set(roots))):
        raise ValueError("invalid cache root list")
    if not {"build_dir/host", "staging_dir/host"}.issubset(roots):
        raise ValueError("incomplete host tool cache")
    toolchains = {r.split("/")[1] for r in roots if r.startswith("build_dir/toolchain-")}
    staged = {r.split("/")[1] for r in roots if r.startswith("staging_dir/toolchain-")}
    if not toolchains or toolchains != staged:
        raise ValueError("incomplete matched toolchain build/staging cache")
    if kind == "full" and not any(r.startswith("build_dir/target-") or r.endswith("/hostpkg") for r in roots):
        raise ValueError("no reusable full-stage artifacts")
    return roots


def pipeline(commands, **kwargs):
    """Check every stage, not merely split/tar's (last program's) exit status."""
    processes = []
    upstream = None
    try:
        for n, argv in enumerate(commands):
            child = subprocess.Popen(argv, stdin=upstream,
                                     stdout=subprocess.PIPE if n < len(commands)-1 else None,
                                     **kwargs)
            processes.append(child)
            if upstream is not None:
                upstream.close()
            upstream = child.stdout
        results = [p.wait() for p in processes]
        if any(results):
            raise RuntimeError(f"pipeline failed: {results}")
    finally:
        if upstream is not None:
            upstream.close()
        for p in processes:
            if p.poll() is None:
                p.kill()
            p.wait()


def pack(root, out, key, kind, chunk_bytes=CHUNK):
    roots = checked_roots(roots_from(root, kind), kind)
    excludes = cache_exclusions(root, roots, base_save=kind == "base")
    # Download inputs are always fetched and fingerprinted afresh; never
    # archive dl/ (including mutable filenames or arbitrary private data).
    pipeline([
        ["tar", "-C", str(root), "--create", "--file=-", "--numeric-owner", "--no-wildcards-match-slash",
         *excludes, "--", *roots],
        ["zstd", "-T0", "-3", "-c"],
        ["split", "-d", "-a", "4", "-b", str(chunk_bytes), "-", str(out / "chunk-")],
    ])
    chunks = []
    for i, path in enumerate(sorted(out.glob("chunk-*"))):
        if path.name != f"chunk-{i:04d}" or not path.is_file():
            raise ValueError("bad split output")
        size = path.stat().st_size
        if size <= 0 or size > chunk_bytes:
            raise ValueError("invalid split size")
        chunks.append({"name": path.name, "size": size, "sha256": hash_file(path)})
    if not chunks or any(c["size"] != chunk_bytes for c in chunks[:-1]):
        raise ValueError("incomplete split output")
    manifest = dict(schema=SCHEMA, key=key, kind=kind, roots=roots,
                    chunk_bytes=chunk_bytes, chunks=chunks)
    (out / "cache.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def verify_chunks(folder, key, kind, chunk_bytes=CHUNK):
    mpath = folder / "cache.json"
    if not mpath.is_file() or mpath.is_symlink() or mpath.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("cache manifest is absent/oversized")
    obj = json.loads(mpath.read_text())
    if (obj["schema"] != SCHEMA or obj["key"] != key or obj["kind"] != kind
            or obj["chunk_bytes"] != chunk_bytes):
        raise ValueError("cache schema, key, kind or split mismatch")
    roots = checked_roots(obj["roots"], kind)
    chunks = obj["chunks"]
    if not isinstance(chunks, list) or not 1 <= len(chunks) <= 10000:
        raise ValueError("invalid chunk list")
    paths = []
    for i, row in enumerate(chunks):
        name = f"chunk-{i:04d}"
        if row["name"] != name or not HEX.fullmatch(row["sha256"]):
            raise ValueError("invalid chunk identity")
        size = row["size"]
        if (type(size) != int or not 1 <= size <= chunk_bytes
                or (i < len(chunks) - 1 and size != chunk_bytes)):
            raise ValueError("invalid chunk size")
        path = folder / name
        if (not path.is_file() or path.is_symlink() or path.stat().st_size != size
                or hash_file(path) != row["sha256"]):
            raise ValueError(f"missing/corrupt cache chunk {name}")
        paths.append(path)
    if {p.name for p in folder.iterdir()} != {"cache.json", *(p.name for p in paths)}:
        raise ValueError("unexpected archive contents")
    return roots, paths


def verify_tree(stage, roots):
    """Reject undeclared filesystem entries before moving anything into the build."""
    ancestors = set()
    for name in roots:
        p = Path(name)
        for ancestor in p.parents:
            if ancestor != Path("."):
                ancestors.add(str(ancestor))
        path = stage / p
        if not path.is_dir() or path.is_symlink() or not any(path.iterdir()):
            raise ValueError(f"cache root is not a nonempty directory: {name}")
    # Only the expected directory structure above roots may exist. GNU tar
    # rejects unsafe absolute/traversal entries and does not extract through
    # path-leading symlinks. Roots/ancestors cannot themselves be symlinks.
    def inspect(parent):
        for p in parent.iterdir():
            name = str(p.relative_to(stage))
            if name in roots:
                continue
            if name not in ancestors or not p.is_dir() or p.is_symlink():
                raise ValueError(f"unexpected staged path {name}")
            inspect(p)
    inspect(stage)


class RollbackFailure(Exception):
    """Never downgrade unresolved live-tree mutations into a cache miss."""


def install(root, stage, backup, roots):
    """Same-filesystem rename with rollback on an installation error."""
    moved = []
    old = []
    new_parents = []
    try:
        for name in roots:
            dest = root / name
            for parent in reversed(dest.parents):
                if parent == root or root not in parent.parents:
                    continue
                if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                    raise ValueError(f"unsafe build destination {parent}")
                if not parent.exists():
                    parent.mkdir()
                    new_parents.append(parent)
            if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
                raise ValueError(f"unsafe destination {dest}")
            if dest.exists():
                saved = backup / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                dest.rename(saved)
                old.append((saved, dest))
            (stage / name).rename(dest)
            moved.append((dest, stage / name))
    except BaseException:
        try:
            for live, original in reversed(moved):
                live.rename(original)
            for saved, live in reversed(old):
                saved.rename(live)
            for parent in reversed(new_parents):
                parent.rmdir()
        except BaseException as exc:
            raise RollbackFailure("cache installation rollback failed; refusing to build") from exc
        raise


def restore_local(root, folder, scratch, key, kind, chunk_bytes=CHUNK):
    roots, paths = verify_chunks(folder, key, kind, chunk_bytes)
    stage = scratch / "stage"
    stage.mkdir()
    # Chunks are streamed; no second giant compressed/uncompressed tar file.
    pipeline([
        ["cat", "--", *map(str, paths)],
        ["zstd", "-dc"],
        ["tar", "-C", str(stage), "--extract", "--file=-", "--no-same-owner",
         "--no-same-permissions"],
    ])
    verify_tree(stage, roots)
    scan_exclusions(stage, roots, restoring=True)
    backup = scratch / "backup"
    backup.mkdir()
    install(root, stage, backup, roots)


def registry_flags(repo):
    # Explicitly local test registries only; never downgrade GHCR TLS.
    return ["--plain-http"] if re.match(r"^(localhost|127\.0\.0\.1):[0-9]+/", repo) else []


def registry_tags(repo):
    result = subprocess.run(["oras", "repo", "tags", *registry_flags(repo), repo],
                            text=True, capture_output=True)
    if result.returncode == 0:
        return result.stdout.splitlines()
    if re.search(r"(?i)(NAME_UNKNOWN|repository name not known|repository not found|404 Not Found)", result.stderr):
        return []  # fresh repository can be bootstrapped by the first save
    raise RuntimeError(f"registry tag list failed: {result.stderr.strip()}")


def candidates(tags, key, base_key=None):
    base_key = base_key or key
    valid = []
    for tag in tags:
        match = TAG.fullmatch(tag)
        if match and match[2] == (key if match[1] == "full" else base_key):
            valid.append((match[1] == "full", int(match[3]), int(match[4]), tag))
    return [row[-1] for row in sorted(valid, reverse=True)]


def save_remote(args):
    tags = registry_tags(args.repo)
    tag = f"{args.kind}-{args.key}-r{args.run}-a{args.attempt}"
    # No :latest, no mutation of an existing immutable tag; if a newer matching
    # same-kind run is already published, an older completion need not upload.
    for existing in candidates(tags, args.key):
        match = TAG.fullmatch(existing)
        if match[1] == args.kind and (int(match[3]), int(match[4])) >= (args.run, args.attempt):
            print(f"Skip upload: same/newer {args.kind} cache already exists")
            return
    with tempfile.TemporaryDirectory(prefix="cache-pack-", dir=args.root.parent, ignore_cleanup_errors=True) as name:
        folder = Path(name)
        manifest = pack(args.root, folder, args.key, args.kind)
        # Annotate image source so GitHub can associate the package with this repository.
        cmd = ["oras", "push", *registry_flags(args.repo), f"{args.repo}:{tag}",
               "--artifact-type", "application/vnd.openwrt.buildcache.v2"]
        repository = os.getenv("GITHUB_REPOSITORY")
        if repository:
            cmd += ["--annotation", f"org.opencontainers.image.source=https://github.com/{repository}"]
        cmd += ["cache.json:application/vnd.openwrt.buildcache.manifest.v2+json"]
        cmd += [f"{c['name']}:application/vnd.openwrt.buildcache.chunk.v2+zstd"
                for c in manifest["chunks"]]
        run(cmd, cwd=folder)
        print(f"Saved immutable cache {tag}")


def restore_remote(args):
    tags = registry_tags(args.repo)
    # Prefer a verified successful archive even if a newer base-only run exists.
    counts = {"base": 0, "full": 0}
    for tag in candidates(tags, args.key, args.base_key):
        kind = TAG.fullmatch(tag)[1]
        archive_key = args.key if kind == "full" else args.base_key
        if counts[kind] >= 3:
            continue
        counts[kind] += 1
        try:
            with tempfile.TemporaryDirectory(prefix="cache-restore-", dir=args.root.parent, ignore_cleanup_errors=True) as name:
                scratch = Path(name)
                folder = scratch / "chunks"
                folder.mkdir()
                run(["oras", "pull", *registry_flags(args.repo), "--output", str(folder), f"{args.repo}:{tag}"])
                restore_local(args.root, folder, scratch, archive_key, kind)
                print(f"Restored verified cache {tag}")
                return kind
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            print(f"Cache {tag} rejected: {exc}")
    return "none"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("restore", "save"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--key", required=True, help="exact full key for restore; actual archive key for save")
    parser.add_argument("--base-key", help="compatible base-only restore key; defaults to --key")
    parser.add_argument("--kind", choices=("base", "full"))
    parser.add_argument("--run", type=int)
    parser.add_argument("--attempt", type=int)
    args = parser.parse_args()
    args.root = args.root.resolve(strict=True)
    args.base_key = args.base_key or args.key
    if not HEX.fullmatch(args.key) or not HEX.fullmatch(args.base_key):
        parser.error("keys must be SHA-256 digests")
    if not args.root.is_dir():
        parser.error("root is not a directory")
    if args.command == "save" and (not args.kind or not args.run or args.run < 1
                                   or not args.attempt or args.attempt < 1):
        parser.error("save needs positive run/attempt and kind")
    kind = "none"
    try:
        if args.command == "restore":
            kind = restore_remote(args)
        else:
            save_remote(args)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"Cache {args.command} unavailable: {exc}; build continues without it")
    if args.command == "restore":
        print(f"Cache result: {kind}")
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write(f"kind={kind}\n")


if __name__ == "__main__":
    main()
