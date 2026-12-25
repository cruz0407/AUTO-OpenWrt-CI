"""Regression through the actual Lienol recipe, pinned svn1113 sources and ccache.

Usage: python3 tests/ci_vlmcsd_ccache_smoke.py LIENOL_CHECKOUT SOURCE_ARCHIVE
Requires gcc, gcc-ar, ccache and GNU patch. No daemon or protocol runtime is used.
The host GCC is used as a command-shaped stand-in for the CI musl cross compiler.
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
DIY=ROOT/"diy_part/lede_diy/diy-part3.sh"
SHA="62f55c48f5de1249c2348ab6b96dabbe7e38899230954b0c8774efb01d9c42cc"


def run(*args,cwd=None,env=None,ok=True):
    result=sp.run([str(a) for a in args],cwd=cwd,env=env,stdout=sp.PIPE,stderr=sp.STDOUT,text=True)
    if ok and result.returncode:
        print(result.stdout)
        result.check_returncode()
    return result


def main():
    feed,archive=Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve()
    assert hashlib.sha256(archive.read_bytes()).hexdigest()==SHA
    assert (feed/"other/lean/vlmcsd/Makefile").is_file()
    with tempfile.TemporaryDirectory() as d:
        t=Path(d)
        linked=t/"feeds/lienol/other/lean/vlmcsd"
        linked.parent.mkdir(parents=True)
        shutil.copytree(feed/"other/lean/vlmcsd",linked)
        active=t/"package/feeds/lienol/vlmcsd"
        active.parent.mkdir(parents=True)
        active.symlink_to(linked,target_is_directory=True)
        # The final DIY entry point also installs the scoped ICU fix.
        # Its real recipe and source are exercised by ci_icu_ccache_smoke.sh.
        icu=t/"feeds/packages/libs/icu"
        icu.mkdir(parents=True)
        (icu/"Makefile").write_text(
            "PKG_NAME:=icu4c\nMAJOR_VERSION:=72\nMINOR_VERSION:=1\n"
            "PKG_HASH:=a2d2d38217092a7ed56635e34467f92f976b370e20182ad325edea6681a71d68\n"
        )
        icu_active=t/"package/feeds/packages/icu"
        icu_active.parent.mkdir(parents=True)
        icu_active.symlink_to(icu,target_is_directory=True)
        recipe=linked/"Makefile"
        original=recipe.read_bytes()
        for _ in range(2):
            run("bash",DIY,cwd=t)
        p=linked/"patches/950-ccache-compiler-name.patch"
        assert p.is_file() and recipe.read_bytes()==original
        # Drift and wrong active recipe must never be silently patched.
        recipe.write_bytes(original.replace(SHA.encode(),b"0"*64))
        assert run("bash",DIY,cwd=t,ok=False).returncode!=0
        recipe.write_bytes(original)
        active.unlink()
        active.symlink_to(recipe.parent.parent,target_is_directory=True)
        assert run("bash",DIY,cwd=t,ok=False).returncode!=0
        active.unlink()
        active.symlink_to(linked,target_is_directory=True)
        original_patch=p.read_bytes()
        p.write_bytes(b"changed")
        assert run("bash",DIY,cwd=t,ok=False).returncode!=0
        p.write_bytes(original_patch)

        run("tar","-xzf",archive,"-C",t)
        source=t/"vlmcsd-svn1113"
        (source/"build").mkdir()
        tools=t/"tools"
        tools.mkdir()
        target="x86_64-openwrt-linux-musl-gcc"
        for exe,name in (("gcc",target),("gcc-ar",target+"-ar")):
            (tools/name).symlink_to(shutil.which(exe))
        env={**os.environ,"PATH":str(tools)+os.pathsep+os.environ["PATH"],
             "CCACHE_DIR":str(t/"ccache"),"CCACHE_COMPILERCHECK":"content","CCACHE_CONFIGPATH":"/dev/null"}
        def make(wrapper, verbose="1"):
            cc=("ccache " if wrapper else "")+target
            return run("make","-C",source/"src","FROM_PARENT=1","CC="+cc,
                       "AR="+target+"-ar","VERBOSE="+verbose,"../build/crypto.o",env=env,ok=False)
        before=make(True)
        assert before.returncode!=0 and "with multiple files" in before.stdout
        assert '-DVLMCSD_COMPILER=\\\"ccache '+target in before.stdout
        print("OLD reproduced:",next(line for line in before.stdout.splitlines() if "multiple files" in line))
        # Native OpenWrt patch application (same -p1) with zero fuzz.
        run("patch","--fuzz=0","-p1","-i",p,cwd=source)
        obj=source/"build/crypto.o"
        run("ccache","--zero-stats",env=env)
        after=make(True)
        assert after.returncode==0,after.stdout
        assert obj.is_file() and obj.stat().st_size>0
        assert '-DVLMCSD_COMPILER=\\\"'+target+'\\\"' in after.stdout
        obj.unlink()
        again=make(False)
        assert again.returncode==0 and obj.is_file(),again.stdout
        run("file",obj)
        stats=run("ccache","--print-stats",env=env).stdout
        stat={k:int(v) for k,v in (line.split() for line in stats.splitlines())}
        assert stat["cache_miss"]>=1
        print("PASS: active feed recipe injection + idempotence, exact source drift/path/conflict guards; actual ccache and plain GCC both compile pinned native crypto.o; ccache miss =",stat["cache_miss"])
        # No output binary is executed. Exercise the normal recipe build entry
        # all/default as well; exact cross-toolchain equivalence remains CI-only.
        for wrapper in (True,False):
            run("make","-C",source,"clean",env=env,ok=False)
            cc=("ccache " if wrapper else "")+target
            all_result=run("make","-C",source,"CC="+cc,"AR="+target+"-ar","STRIP=0",
                           "MAX_THREADS=2","VERBOSE=1",env=env,ok=False)
            assert all_result.returncode==0,all_result.stdout
            built=source/"bin/vlmcsd"
            assert built.is_file() and built.stat().st_size>0
            print("PASS: complete native source make, compiler",cc,"(built binary not executed)")
if __name__=="__main__": main()
