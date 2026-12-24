"""Cold then warm GCC across a real zstd archive and a recreated build directory.
Checks the persisted directory contract, not the GitHub cache service or remote speed."""
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

APP=Path(__file__).resolve().parents[1]/"compile_script/compiler-cache.sh"


def main():
    with tempfile.TemporaryDirectory() as td:
        t=Path(td)
        work=t/"openwrt"
        work.mkdir()
        saved=t/"compiler.tar.zst"
        for cold in (True,False):
            (work/".config").write_text('CONFIG_CCACHE=y\nCONFIG_CCACHE_DIR=""\n')
            (work/"probe.c").write_text("int checksum_probe(void){return 42;}\n")
            if not cold:
                sp.run(["tar","--zstd","-xf",saved,"-C",work],check=True)
            github_env=t/"exported"
            github_env.write_text("")
            env={**os.environ,"GITHUB_ENV":str(github_env),"CCACHE_DIR":str(work/".ccache"),"CCACHE_COMPILERCHECK":"content"}
            sp.run(["bash",APP,"init"],cwd=work,env=env,check=True)
            env.update(dict(line.split("=",1) for line in github_env.read_text().splitlines()))
            sp.run(["ccache","gcc","-c","probe.c","-o","probe.o"],cwd=work,env=env,check=True)
            sp.run(["bash",APP,"stats"],cwd=work,env=env,check=True)
            raw=sp.check_output(["ccache","--print-stats"],cwd=work,env=env,text=True)
            stat={k:int(v) for k,v in (line.split() for line in raw.splitlines())}
            hits=stat.get("direct_cache_hit",0)+stat.get("preprocessed_cache_hit",0)
            assert (hits,stat["cache_miss"])==((0,1) if cold else (1,0))
            if cold:
                obj=(work/"probe.o").read_bytes()
                sp.run(["tar","--zstd","-cf",saved,"-C",work,".ccache"],check=True)
                shutil.rmtree(work)
                work.mkdir()
            else:
                assert (work/"probe.o").read_bytes()==obj
        print("PASS: fresh checkout, restored separate .ccache archive; cold 0 hits/1 miss -> warm 1 hit/0 misses; object bytes identical")


if __name__=="__main__": main()
