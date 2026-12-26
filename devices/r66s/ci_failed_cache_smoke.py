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


def fail(root,native):
    try:
        v.check(root,native,v.VERSIONS)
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
            # A real Ubuntu 4.5.1 compile produces obsolete format-0 results.
            # Do not allow old external/unchecked formats into the failure cache.
            old=work/"old.c";old.write_text("int old(void){return 99;}\n")
            run(host,"gcc","-c",old,"-o",work/"old.o",env=env)
            fail(cache,native)
            print(f"PASS {label}: warm direct hit; wrong type, checksum corruption, old format-0 rejected.")
    print("PASS: real Ubuntu 4.5.1 numeric metadata accepted, obsolete result entries fail closed; real 4.10.2/4.12.1 accepted.")
if __name__=="__main__": main()
