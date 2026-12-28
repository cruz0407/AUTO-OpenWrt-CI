#!/usr/bin/env python3
"""Genuine runner and OpenWrt ccache versions; no real job, network, or payload log.
Usage: ci_failed_cache_smoke.py HOST_4.5.1 NATIVE_4.10.2 NATIVE_4.12.1
"""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("validate",HERE/"validate-ccache.py")
v=importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)


def run(*args, env=None):
    subprocess.run([str(x) for x in args],env=env,stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL,check=True)


def fail(root,native,old=None):
    try:
        v.check(root,native,v.VERSIONS,old_inspector=old or v.OLD_INSPECTOR)
    except (v.Refusal,OSError,subprocess.SubprocessError):
        return
    raise AssertionError("unexpected valid failure cache")


def main():
    host,lede,immortal=map(lambda p:Path(p).resolve(),sys.argv[1:])
    for native,label in ((lede,"LEDE 4.10.2"),(immortal,"ImmortalWrt 4.12.1")):
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)
            cache=work/".ccache"
            temp=work/"external-temp";temp.mkdir()
            env={**os.environ,"CCACHE_DIR":str(cache),"CCACHE_CONFIGPATH":"/dev/null",
                 "CCACHE_COMPILERCHECK":"content","CCACHE_TEMPDIR":str(temp)}
            # Reproduce mixed actual CI initialization: Ubuntu 4.5.1
            # writes the stats; newly built native tool compiles source.
            run(host,"--zero-stats",env=env)
            sample=next(cache.rglob("stats")).read_bytes()
            assert len(sample.splitlines())==42
            count=256
            def compile_one(i):
                p=work/f"probe{i}.c"
                p.write_text(f"int check_{i}(void) {{ return {i}; }}\n")
                run(native,"gcc","-c",p,"-o",work/f"probe{i}.o",env=env)
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(compile_one,range(count)))
            # Host init stats and new native results coexist. Ensure actual
            # output verification succeeds with the normal metadata.
            t=time.monotonic()
            n,results=v.check(cache,native,v.VERSIONS)
            seconds=time.monotonic()-t
            assert results==count
            print(f"PASS {label}: 4.5.1 init + {count} actual native GCC results; {n} inventory entries; {seconds:.3f}s checked.")
            # Exercise the exact workflow entrypoint and native tool path.
            stage=work/"staging_dir/host/bin"
            stage.mkdir(parents=True)
            shutil.copy2(native,stage/"ccache")
            actual=subprocess.run([sys.executable,HERE/"validate-ccache.py"],cwd=work,env=env,
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            assert actual.returncode==0 and f"{count} results" in actual.stdout
            # Existing actual result must hit on same compiler after validation.
            run(native,"--zero-stats",env=env)
            run(native,"gcc","-c",work/"probe0.c","-o",work/"again.o",env=env)
            counters=subprocess.check_output([str(native),"--print-stats"],env=env,text=True)
            assert dict(line.split() for line in counters.splitlines())["direct_cache_hit"]=="1"
            # Corrupt one genuine payload, retaining format-1 header and name.
            r=next(p for p in cache.rglob("*R") if p.is_file())
            original=r.read_bytes()
            r.write_bytes(original[:-1]+bytes([original[-1]^1]))
            fail(cache,native)
            actual=subprocess.run([sys.executable,HERE/"validate-ccache.py"],cwd=work,env=env,
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            assert actual.returncode!=0 and r.name not in actual.stdout+actual.stderr
            r.write_bytes(original)
            # Real entry under wrong suffix is refused, even with valid checksum.
            wrong=r.with_name(r.name[:-1]+"M");r.rename(wrong)
            fail(cache,native);wrong.rename(r)
            # A real Ubuntu 4.5.1 compile creates legacy format-0 entries.
            # The independent, non-null checksum and payload checks must
            # accept only well-formed entries from the exact old producer.
            old=work/"old.c";old.write_text("int old(void){return 99;}\n")
            run(host,"gcc","-c",old,"-o",work/"old.o",env=env)
            total,results=v.check(cache,native,v.VERSIONS,old_inspector=host)
            assert results==count+1
            legacy=next(p for p in cache.rglob("*R") if p.is_file() and p.read_bytes()[:3]==b"\xcc\xac\x00")
            original=legacy.read_bytes()
            header_len=15+len(v.OLD_VERSION)+1+8
            header=bytearray(original[:header_len])
            tail=original[header_len:]
            size=int.from_bytes(header[-8:],"big")
            if header[4]==1:
                plain=v.zstd_exact(tail,size-header_len)
                legacy.write_bytes(original+b"garbage")
                fail(cache,native,host)
            else:
                plain=tail
            content=plain[:-16]
            # Convert to uncompressed representation with recalculated
            # checksum; isolate malformed payload validation from checksum.
            header[4]=0; header[5]=0
            def fixture(payload,zero=False):
                prefix=bytearray(header)
                prefix[-8:]=(header_len+len(payload)+16).to_bytes(8,"big")
                body=bytes(prefix)+payload
                digest=subprocess.check_output([str(host),"--checksum-file","-"],input=body,env=env,
                                               stderr=subprocess.DEVNULL).strip()
                return body+(bytes(16) if zero else bytes.fromhex(digest.decode("ascii")))
            legacy.write_bytes(fixture(content))
            assert v.check(cache,native,v.VERSIONS,old_inspector=host)[1]==count+1
            for bad in (fixture(content,zero=True),fixture(content+b"garbage"),
                        fixture(content[:2]+b"\x01"+content[3:]),
                        fixture(content[:3]+b"\xff"+content[4:]),
                        fixture(content)[:-1]+bytes([fixture(content)[-1]^1]),
                        original[:4]+b"\xff"+original[5:],
                        original[:15]+b"9.9.9"+original[20:],
                        original[:header_len-8]+(v.LIMIT+1).to_bytes(8,"big")+original[header_len:]):
                legacy.write_bytes(bad)
                fail(cache,native,host)
            legacy.write_bytes(original)
            # File aliases remain rejected by the original inventory guard.
            alias=legacy.with_name(legacy.name[:-1]+"M")
            existing=alias.read_bytes() if alias.exists() else None
            if alias.exists(): alias.unlink()
            os.link(legacy,alias);fail(cache,native,host);alias.unlink()
            if existing is not None: alias.write_bytes(existing)
            print(f"PASS {label}: warm direct hit; genuine 4.5.1 format-0 accepted; corruption, raw, unknown type/version, zero checksum, overlimit, trailing and aliases rejected.")
    print("PASS: strict real mixed 4.5.1 + 4.10.2/4.12.1 compiler cache validation.")

if __name__=="__main__": main()
