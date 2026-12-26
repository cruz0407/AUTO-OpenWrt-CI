#!/usr/bin/env python3
"""Fail-closed inventory check for the trusted R66S failed-build cache.

This is a format/integrity check, NOT a privacy or hostile producer guarantee.
Never print filenames, unknown header bytes, or ccache inspection output.
"""
from pathlib import Path
import os
import re
import stat
import subprocess
import sys
import time

# Native OpenWrt recipe versions. Verified by actual packaged ccache binaries.
VERSIONS = (b"4.10.2", b"4.12.1")
# Jammy's exact 4.5.1 system ccache initializes 42 counters before the
# OpenWrt tools build. Its old format-0 objects are NOT accepted because the
# reviewed native --inspect/self-contained format-1 check is unavailable.
STATS_LINES = (42, 84, 85)
TAG = (b"Signature: 8a477f597d28d172789f06886806bc55\n"
       b"# This file is a cache directory tag created by ccache.\n"
       b"# For information about cache directory tags, see:\n"
       b"#\thttp://www.brynosaurus.com/cachedir/\n")
HEX = re.compile(r"[0-9a-f]")
DIGEST = re.compile(r"[0-9a-f]{4}[0-9a-v]{28}[02468acegikmoqsu][RM]")
LIMIT = 256 * 1024 * 1024
MAX_FILES = 120000
MAX_SECONDS = 480


class Refusal(Exception):
    pass


def check_entry(path, name, inspector, env):
    # Header from official CacheEntry.cpp/.hpp v4.10.2 & 4.12.1:
    # ccac magic, fmt=1, entry type, compression type/level, self-contained,
    # creation time, version str, namespace str, size; payload and checksum.
    st=path.lstat()
    if not 40 <= st.st_size <= LIMIT:
        raise Refusal("entry size outside reviewed bounds")
    with path.open("rb") as f:
        fixed=f.read(15)
        if fixed[:3] != b"\xcc\xac\x01" or len(fixed)!=15:
            raise Refusal("unknown cache entry header")
        if fixed[3] != (0 if name.endswith("R") else 1) or fixed[4] not in (0,1) or fixed[6]!=1:
            raise Refusal("wrong entry type/compression or external data")
        n=f.read(1)
        if not n or f.read(n[0]) not in VERSIONS:
            raise Refusal("unreviewed cache producer version")
        nslen=f.read(1)
        if not nslen:
            raise Refusal("missing cache namespace")
        # Both R66S branches use the empty namespace (LEDE sets one only
        # for ARC). Never permit arbitrary namespace metadata.
        if f.read(nslen[0]) != b"" or nslen[0]!=0:
            raise Refusal("unknown cache namespace")
        size=f.read(8)
        if len(size)!=8 or not f.tell()+16 < int.from_bytes(size,"big") <= LIMIT:
            raise Refusal("invalid uncompressed entry size")
    # Official --inspect parses the actual manifest/result and verify_checksum().
    # Do not capture/display diagnostic or payload. The local cache may contain
    # normal compiler diagnostics and paths. No extraction is performed.
    # The result inspector emits fixed type/size metadata, not cached bytes.
    # Check raw-file records too, rather than trusting only the header.
    # Manifest inspection can print paths, so discard that output entirely.
    result=subprocess.run([str(inspector),"--inspect",str(path)],env=env,
                          stdout=subprocess.PIPE if name.endswith("R") else subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL,timeout=8)
    if result.returncode:
        raise Refusal("native cache entry validation rejected")
    # Both reviewed releases' Result::file_type_to_string() can emit the
    # fixed marker <unknown type> while deserialization/checksum still pass.
    if name.endswith("R") and (len(result.stdout)>65536 or
            b"<unknown type>" in result.stdout.lower() or
            b"\nRaw file #" in result.stdout or b"\nEmbedded file #" not in result.stdout):
        raise Refusal("result contains external or unsupported records")


def check_stats(path, size):
    if not 0 < size <= 4096:
        raise Refusal("unknown stats size")
    data=path.read_bytes()
    lines=data.split(b"\n")[:-1]
    if len(lines) not in STATS_LINES or not data.endswith(b"\n") or any(
        not re.fullmatch(rb"(?:0|[1-9][0-9]{0,19})", line) or int(line)>2**64-1 for line in lines
    ):
        raise Refusal("unknown stats format")


def check(root, inspector, versions):
    env={**os.environ,"CCACHE_DIR":str(root),"CCACHE_CONFIGPATH":"/dev/null"}
    st=inspector.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:
        raise Refusal("native inspector is not an independent regular file")
    version=subprocess.check_output([str(inspector),"--version"],env=env,stderr=subprocess.DEVNULL,timeout=8).splitlines()
    if not version or version[0] not in tuple(b"ccache version "+v for v in versions):
        raise Refusal("unreviewed native inspector version")
    root_st=root.lstat()
    if not stat.S_ISDIR(root_st.st_mode):
        raise Refusal("cache root not a real directory")
    count=results=0
    deadline=time.monotonic()+MAX_SECONDS
    stack=[(root,())]
    while stack:
        directory,components=stack.pop()
        for entry in directory.iterdir():
            count+=1
            if count>MAX_FILES or time.monotonic()>deadline:
                raise Refusal("validation work exceeded reviewed bounds")
            info=entry.lstat()
            name=entry.name
            depth=len(components)
            if stat.S_ISDIR(info.st_mode):
                if depth==0 and name=="lock" and not any(entry.iterdir()):
                    continue  # native ccache leaves an empty lock directory
                if depth>=4 or not HEX.fullmatch(name):
                    raise Refusal("unknown cache directory layout")
                stack.append((entry,components+(name,)))
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                raise Refusal("cache contains link or special file")
            if name=="stats" and depth in (1,2):
                check_stats(entry,info.st_size)
            elif name=="CACHEDIR.TAG" and depth==1:
                if info.st_size!=len(TAG) or entry.read_bytes()!=TAG:
                    raise Refusal("unknown cache tag metadata")
            elif 2<=depth<=4 and DIGEST.fullmatch("".join(components)+name):
                check_entry(entry,name,inspector,env)
                results+=name.endswith("R")
            else:
                raise Refusal("unknown cache file layout")
    if not results:
        raise Refusal("no validated compiler result entries")
    return count,results


def main():
    try:
        # No command-line-controlled paths: invoked in the real OpenWrt root.
        cwd=Path.cwd()
        for part in ("staging_dir","staging_dir/host","staging_dir/host/bin"):
            if not stat.S_ISDIR((cwd/part).lstat().st_mode):
                raise Refusal("native inspector parent is not a real directory")
        count,results=check(cwd/".ccache",cwd/"staging_dir/host/bin/ccache",VERSIONS)
    except (Refusal,OSError,ValueError,subprocess.SubprocessError) as exc:
        # Only fixed categories; never interpolate OS/subprocess exception paths.
        category=str(exc) if isinstance(exc,Refusal) else "local validation unavailable"
        print("Failed-build compiler cache skipped: "+category)
        return 1
    print(f"Validated native compiler cache inventory: {count} entries, {results} results")
    return 0


if __name__=="__main__":
    sys.exit(main())
