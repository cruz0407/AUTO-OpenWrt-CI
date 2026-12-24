"""Exercise each real upstream's find_md5 + timestamp.pl across fresh-checkout mtimes.
Pass local LEDE and ImmortalWrt trees prepared through make defconfig (host mkhash)."""
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
INPUTS=ROOT/"compile_script/build-inputs.py"


def module(path, name):
    spec=spec_from_file_location(name,path)
    m=module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

key=module(ROOT/"compile_script/cache-key.py","keys")
inputs=module(INPUTS,"inputs")


def sh(*args,cwd=None,env=None):
    return sp.check_output([str(a) for a in args],cwd=cwd,env=env,text=True).strip()


def main(up, platform):
    up=up.resolve()
    with tempfile.TemporaryDirectory() as td:
        wd=Path(td)
        project=wd/"project"
        project.mkdir()
        tree=project/"openwrt"
        tree.mkdir()
        recipe=tree/"tools"/"demo"
        recipe.mkdir(parents=True)
        (tree/"dl").mkdir()
        archive=tree/"dl"/"demo.tar.xz"
        archive.write_bytes(b"immutable source fixture")
        f=recipe/"Makefile"
        f.write_text("# immutable recipe\n")
        (tree/".gitignore").write_text(".config\ndl/\nbuild_dir/\nfeeds/\n")
        (tree/".config").write_text('CONFIG_CCACHE=y\nCONFIG_CCACHE_DIR=""\nCONFIG_TARGET_x86=y\nCONFIG_TARGET_x86_64=y\nCONFIG_TARGET_ARCH_PACKAGES="x86_64"\n')
        sh("git","init","-q",tree)
        sh("git","-C",tree,"add",".")
        sh("git","-C",tree,"-c","user.name=fixture","-c","user.email=fixture@example.invalid","commit","-qm","fixture")
        mk=wd/"stamp.mk"
        mk.write_text('include '+str(up/'include/depends.mk')+'\nMKHASH:='+str(up/'staging_dir/host/bin/mkhash')+'\nall:\n\t@$(call find_md5,$(CURDIR)/tools/demo,)\n')
        def stamp(): return sh("make","--no-print-directory","-f",mk,cwd=tree)
        def namespace():
            digest=inputs.download_digest(tree)[0]
            return key.keys(tree,project,platform,"x86_64",host="unchanged-host",base_downloads=digest,full_downloads=digest)
        def normalize():
            sh(sys.executable,INPUTS,"normalize",cwd=tree,env=dict(os.environ,CACHE_ALLOWED="true"))
        normalize()
        okstamp=stamp()
        keys=namespace()
        stored=tree/"build_dir"/".prepared"
        stored.parent.mkdir()
        stored.write_text("archived generated output")
        os.utime(stored,(1700000000,1700000000))
        stamp_mtime=stored.stat().st_mtime_ns
        # Reproduce new checkout/download with identical bytes but newer clocks.
        os.utime(f,(1800000000,1800000000))
        os.utime(archive,(1800000000,1800000000))
        assert stamp()!=okstamp
        assert sp.run([up/"scripts/timestamp.pl","-n",stored,recipe],cwd=tree).returncode!=0
        normalize()
        assert namespace()==keys and stamp()==okstamp and stored.stat().st_mtime_ns==stamp_mtime
        assert sp.run([up/"scripts/timestamp.pl","-n",stored,recipe],cwd=tree).returncode==0
        # A same-mtime, same-name, different-byte input must not reuse state,
        # even if the upstream prepared name alone would accept it.
        f.write_text("# changed recipe\n")
        normalize()
        assert stamp()==okstamp and namespace()!=keys
        f.write_text("# immutable recipe\n")
        normalize()
        assert namespace()==keys
        f.rename(recipe/"renamed")
        assert namespace()!=keys
        (recipe/"renamed").unlink()
        assert namespace()!=keys
        f.write_text("# immutable recipe\n")
        normalize()
        assert namespace()==keys
        archive.write_bytes(b"replacement under same name")
        normalize()
        assert namespace()!=keys
        archive.write_bytes(b"immutable source fixture")
        archive.rename(archive.with_suffix(".gz"))
        assert namespace()!=keys
        archive.with_suffix(".gz").rename(archive)
        feed=tree/"feeds"/"apps"
        feed.mkdir(parents=True)
        sh("git","init","-q",feed)
        (feed/"recipe").write_text("feed revision")
        sh("git","-C",feed,"add",".")
        sh("git","-C",feed,"-c","user.name=fixture","-c","user.email=fixture@example.invalid","commit","-qm","feed")
        with_feed=namespace()
        (feed/"recipe").write_text("new package recipe")
        assert namespace()[0]!=with_feed[0] and namespace()[1]==with_feed[1]
        (tree/".config").write_text((tree/".config").read_text()+"CONFIG_REPRO_CASE=y\n")
        assert namespace()[1]!=with_feed[1]
        assert stored.stat().st_mtime_ns==stamp_mtime
        print("PASS",platform,sh("git","-C",up,"rev-parse","--short","HEAD"),
              "real prepared stamp + timestamp check; same bytes warm, changed recipe/content/name/deletion/download/feed/config rejected, generated output untouched")


if __name__=="__main__":
    if len(sys.argv)!=3: raise SystemExit("usage: ci_stamp_smoke.py LEDE_TREE IMMORTALWRT_TREE")
    main(Path(sys.argv[1]),"lede")
    main(Path(sys.argv[2]),"immortalwrt")
