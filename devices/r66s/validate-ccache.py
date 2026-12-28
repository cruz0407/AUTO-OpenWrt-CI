#!/usr/bin/env python3
"""Fail-closed inventory check for the trusted R66S failed-build cache.

This is a format/integrity check, NOT a privacy or hostile producer guarantee.
Never print filenames, unknown header bytes, or ccache inspection output.
"""
from pathlib import Path
import os
import ctypes
import re
import stat
import subprocess
import sys
import time

# Native OpenWrt recipe versions. Verified by actual packaged ccache binaries.
VERSIONS = (b"4.10.2", b"4.12.1")
# Jammy's exact 4.5.1 system ccache initializes 42 counters before the
# OpenWrt tools build. Format 0 has no self-contained flag and its native
# reader accepts a null checksum: use separate bounded checks below.
OLD_VERSION = b"4.5.1"
OLD_INSPECTOR = Path("/usr/bin/ccache")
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


def zstd_exact(data, size):
    # Jammy ccache itself links libzstd.so.1. No new packages or privileges.
    if not 0<size<=LIMIT or not 0<len(data)<=LIMIT:
        raise Refusal("legacy compressed input outside reviewed bounds")
    lib=ctypes.CDLL("libzstd.so.1")
    lib.ZSTD_findFrameCompressedSize.argtypes=[ctypes.c_void_p,ctypes.c_size_t]
    lib.ZSTD_findFrameCompressedSize.restype=ctypes.c_size_t
    lib.ZSTD_decompress.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t]
    lib.ZSTD_decompress.restype=ctypes.c_size_t
    lib.ZSTD_isError.argtypes=[ctypes.c_size_t]
    lib.ZSTD_isError.restype=ctypes.c_uint
    frame=lib.ZSTD_findFrameCompressedSize(data,len(data))
    if lib.ZSTD_isError(frame) or frame!=len(data):
        raise Refusal("invalid legacy compressed frame")
    out=ctypes.create_string_buffer(size)
    actual=lib.ZSTD_decompress(out,size,data,len(data))
    if lib.ZSTD_isError(actual) or actual!=size:
        raise Refusal("invalid legacy decompressed size")
    return out.raw


def check_old_payload(payload, result):
    # 4.5.1 Result.cpp / Manifest.cpp: exactly consume the reviewed format-0
    # structure before native inspection. No raw references or unknown types.
    payload=memoryview(payload)
    pos=0
    def take(n):
        nonlocal pos
        if n>len(payload)-pos:
            raise Refusal("truncated legacy payload")
        value=payload[pos:pos+n]
        pos+=n
        return value
    def integer(n):
        return int.from_bytes(take(n),"big")
    def count(n):
        value=integer(n)
        if value>MAX_FILES:
            raise Refusal("legacy payload count exceeded")
        return value
    if integer(1)!=0:
        raise Refusal("unknown legacy payload format")
    if result:
        entries=integer(1)
        if not entries:
            raise Refusal("empty legacy result")
        for _ in range(entries):
            if integer(1)!=0 or integer(1)>7:
                raise Refusal("legacy result contains external or unsupported records")
            take(integer(8))
    else:
        paths=count(4)
        for _ in range(paths):
            take(integer(2))
        includes=count(4)
        for _ in range(includes):
            if integer(4)>=paths:
                raise Refusal("invalid legacy manifest path index")
            take(20+8+8+8)
        results=count(4)
        remaining_indexes=MAX_FILES
        for _ in range(results):
            indexes=count(4)
            remaining_indexes-=indexes
            if remaining_indexes<0:
                raise Refusal("legacy manifest index count exceeded")
            for _ in range(indexes):
                if integer(4)>=includes:
                    raise Refusal("invalid legacy manifest include index")
            take(20)
    if pos!=len(payload):
        raise Refusal("trailing legacy payload data")


def check_old_entry(path,name,env,old_inspector):
    # Format 0: fixed header is 14 bytes rather than 15; payload AND
    # checksum are compressed together. Only exact Jammy producer accepted.
    st=old_inspector.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:
        raise Refusal("legacy inspector is not an independent regular file")
    version=subprocess.check_output([str(old_inspector),"--version"],env=env,
                                    stderr=subprocess.DEVNULL,timeout=8).splitlines()
    if not version or version[0]!=b"ccache version "+OLD_VERSION:
        raise Refusal("unreviewed legacy inspector version")
    with path.open("rb") as f:
        data=f.read(LIMIT+1)
    if not 40<=len(data)<=LIMIT or data[:3]!=b"\xcc\xac\x00":
        raise Refusal("unknown legacy cache header")
    if data[3]!=(0 if name.endswith("R") else 1) or data[4] not in (0,1):
        raise Refusal("unknown legacy entry type or compression")
    if data[14]!=len(OLD_VERSION) or data[15:15+len(OLD_VERSION)]!=OLD_VERSION:
        raise Refusal("unreviewed legacy producer version")
    pos=15+len(OLD_VERSION)
    if data[pos]!=0:
        raise Refusal("unknown legacy cache namespace")
    pos+=1
    size=int.from_bytes(data[pos:pos+8],"big")
    pos+=8
    if not pos+16<size<=LIMIT:
        raise Refusal("invalid legacy uncompressed entry size")
    tail=data[pos:]
    plain=zstd_exact(tail,size-pos) if data[4]==1 else tail
    if len(plain)!=size-pos:
        raise Refusal("invalid legacy payload size")
    content,checksum=plain[:-16],plain[-16:]
    if checksum==bytes(16):
        raise Refusal("missing legacy checksum")
    # Native 4.5.1 --checksum-file - computes exact XXH3-128 bytes over
    # header + uncompressed payload; unlike its dump reader this cannot
    # silently accept a null expected checksum.
    computed=subprocess.check_output([str(old_inspector),"--checksum-file","-"],
                                     input=data[:pos]+content,env=env,
                                     stderr=subprocess.DEVNULL,timeout=8).strip()
    if computed!=checksum.hex().encode("ascii"):
        raise Refusal("legacy checksum mismatch")
    check_old_payload(content,name.endswith("R"))
    # Independently exercise the actual old parser, with verified bytes via
    # stdin and no filesystem raw references. Never expose inspector output.
    option="--dump-result" if name.endswith("R") else "--dump-manifest"
    result=subprocess.run([str(old_inspector),option,"-"],input=data,env=env,
                          stdout=subprocess.PIPE if name.endswith("R") else subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL,timeout=8)
    if result.returncode or (name.endswith("R") and (len(result.stdout)>65536 or
            b"<unknown type>" in result.stdout.lower() or b"\nRaw file #" in result.stdout or
            b"\nEmbedded file #" not in result.stdout)):
        raise Refusal("legacy native cache entry validation rejected")


def check_entry(path, name, inspector, env, old_inspector=OLD_INSPECTOR):
    # Header from official CacheEntry.cpp/.hpp v4.10.2 & 4.12.1:
    # ccac magic, fmt=1, entry type, compression type/level, self-contained,
    # creation time, version str, namespace str, size; payload and checksum.
    st=path.lstat()
    if not 40 <= st.st_size <= LIMIT:
        raise Refusal("entry size outside reviewed bounds")
    with path.open("rb") as f:
        fixed=f.read(15)
        if fixed[:3] == b"\xcc\xac\x00":
            return check_old_entry(path,name,env,old_inspector)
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


def check(root, inspector, versions, old_inspector=OLD_INSPECTOR):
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
                check_entry(entry,name,inspector,env,old_inspector)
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
    except (Refusal,OSError,ValueError,IndexError,subprocess.SubprocessError) as exc:
        # Only fixed categories; never interpolate OS/subprocess exception paths.
        category=str(exc) if isinstance(exc,Refusal) else "local validation unavailable"
        print("Failed-build compiler cache skipped: "+category)
        return 1
    print(f"Validated native compiler cache inventory: {count} entries, {results} results")
    return 0


if __name__=="__main__":
    sys.exit(main())
