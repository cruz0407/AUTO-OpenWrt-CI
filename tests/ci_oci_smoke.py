#!/usr/bin/env python3
"""Real ORAS CLI + disposable loopback-only OCI registry; no GitHub token or Docker."""
import hashlib
import os
from pathlib import Path
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import time
import urllib.request

APP = Path(__file__).resolve().parents[1]/"compile_script/ci-cache.py"
KEY = hashlib.sha256(b"example exact identity").hexdigest()


def run(*args, **kwargs):
    result = sp.run(list(map(str,args)), stdout=sp.PIPE, stderr=sp.STDOUT, text=True, **kwargs)
    print(result.stdout, end="")
    result.check_returncode()
    return result.stdout


def main():
    for exe in ("docker-registry","oras","tar","zstd"):
        if not shutil.which(exe):
            raise SystemExit(exe+" is required")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            port = s.getsockname()[1]
        host = "127.0.0.1:"+str(port)
        repo = host+"/local/openwrt-cache-v2-lede-x86_64"
        cfg=work/"registry.yaml"
        cfg.write_text(f"version: 0.1\nlog:\n  level: warn\nstorage:\n  filesystem:\n    rootdirectory: {work}/blobs\nhttp:\n  addr: {host}\n  secret: public-loopback-fixture\n")
        with (work/"registry.log").open("w") as log, sp.Popen(["docker-registry","serve",cfg], stdout=log,stderr=sp.STDOUT) as reg:
            try:
                for _ in range(100):
                    try:
                        with urllib.request.urlopen("http://"+host+"/v2/",timeout=.5) as r:
                            if r.status == 200:
                                break
                    except OSError:
                        if reg.poll() is not None: raise RuntimeError("registry startup failed")
                        time.sleep(.05)
                source=work/"original"
                source.mkdir()
                for leaf in ("dl","build_dir/host","build_dir/toolchain-x86_64","staging_dir/host","staging_dir/toolchain-x86_64",
                             "build_dir/target-x86_64_musl/zlib-1.3.1","staging_dir/target-x86_64_musl","bin/targets/x86/64"):
                    (source/leaf).mkdir(parents=True,exist_ok=True)
                    (source/leaf/"fixture").write_text(leaf)
                # Realistic base artifacts (tests use no executable binaries from the host).
                for name in ("build_dir/host/stamp/.tools_compile_test","staging_dir/host/bin/test-tool","staging_dir/toolchain-x86_64/bin/test-gcc","build_dir/host/pkg-build/.built",
                             "build_dir/toolchain-x86_64/gcc-final/.built","build_dir/target-x86_64_musl/zlib-1.3.1/.built"):
                    p=source/name
                    p.parent.mkdir(parents=True,exist_ok=True)
                    p.write_text("fixture")
                base=(source/"build_dir/host/fixture")
                lib=(source/"build_dir/target-x86_64_musl/zlib-1.3.1/fixture")
                (source/"key-build").write_text("excluded public dummy")
                basekey = "f"*64
                def invoke(cmd, root, key=KEY, *more):
                    out=work/"job-output"
                    out.write_text("")
                    run(sys.executable,APP,cmd,"--root",root,"--key",key,"--repo",repo,*more,
                        env={**os.environ,"GITHUB_OUTPUT":str(out),"GITHUB_REPOSITORY":"example/test"})
                    return out.read_text().strip()
                def restore(label, expected, key=KEY, base_key=None):
                    tree=work/label
                    tree.mkdir()
                    assert invoke("restore",tree,key,"--base-key",base_key or basekey)=="kind="+expected
                    return tree
                def save(kind, number):
                    invoke("save",source,basekey if kind=="base" else KEY,"--kind",kind,"--run",number,"--attempt",1)
                restore("miss","none")
                save("base",51)
                live=restore("base-only","base")
                assert (live/"build_dir/host/fixture").read_text()==base.read_text() and not (live/lib.relative_to(source)).exists()
                lib.write_text("run 52 success")
                save("full",52)
                # Failure on next run leaves only its base. Delayed earlier full may not supersede run 52.
                save("base",53)
                lib.write_text("old run")
                save("full",50)
                live=restore("newest-available-full","full")
                assert (live/lib.relative_to(source)).read_text()=="run 52 success"
                for excluded in ("staging_dir/target-x86_64_musl","bin","key-build"):
                    assert not (live/excluded).exists()
                live=restore("new-feeds","base","b"*64)
                assert not (live/"dl").exists() and not (live/lib.relative_to(source)).exists()
                restore("other-toolchain","none","b"*64,"c"*64)
                tags=run("oras","repo","tags","--plain-http",repo).splitlines()
                assert sorted(tags)==sorted([f"base-{basekey}-r51-a1",f"base-{basekey}-r53-a1",f"full-{KEY}-r52-a1"])
                print("PASS: cold first save, base recovery, full hit, older writer, newer failed base, separate key, allowlist; 3 immutable tags.")
            finally:
                reg.terminate()
                reg.wait(timeout=5)


if __name__=="__main__":
    main()
