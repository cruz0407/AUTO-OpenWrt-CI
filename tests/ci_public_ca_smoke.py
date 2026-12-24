"""Use actual upstream LibreSSL archives and native install-exec-hook output.

Usage: python3 tests/ci_public_ca_smoke.py EVIDENCE_ROOT
EVIDENCE_ROOT contains native-{3.7.3,4.2.1}/staging_dir/host/etc/ssl/cert.pem
installed by the exact upstream versions with the native OpenWrt configure flags.
Optional PREVIOUS_CACHE_SCRIPT reproduces the old exclusion regression.
"""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

APP = Path(__file__).resolve().parents[1]/"compile_script/ci-cache.py"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    cache = load(APP,"current_cache")
    evidence = Path(sys.argv[1]).resolve()
    previous = load(Path(sys.argv[2]).resolve(),"previous_cache") if len(sys.argv)>2 else None
    for platform,version in (("lede","3.7.3"),("immortalwrt","4.2.1")):
        original = evidence/f"native-{version}"/cache.PUBLIC_CA_PATH
        assert original.is_file() and not original.is_symlink()
        expected = cache.hash_file(original)
        assert expected in cache.PUBLIC_CA_SHA256
        # OpenSSL verifies the whole published X.509 certificate collection is parseable.
        subprocess.run(["openssl","crl2pkcs7","-nocrl","-certfile",str(original),"-outform","DER"],
                       stdout=subprocess.DEVNULL,check=True)
        for kind in ("base","full"):
            with tempfile.TemporaryDirectory() as td:
                work=Path(td)
                tree=work/"tree"
                tree.mkdir()
                for rel in ("build_dir/host","staging_dir/host","build_dir/toolchain-x86_64","staging_dir/toolchain-x86_64",
                            "build_dir/target-x86_64_musl/zlib-1.3.1","staging_dir/target-x86_64_musl","dl","bin"):
                    p=tree/rel
                    p.mkdir(parents=True,exist_ok=True)
                    (p/"fixture").write_text("nonproduction fixture")
                p=tree/cache.PUBLIC_CA_PATH
                p.parent.mkdir(parents=True)
                shutil.copyfile(original,p)
                # Same filename in source directory or target must NOT enter archive.
                (tree/"build_dir/host/cert.pem").write_text("private dummy; not a public CA")
                (tree/"build_dir/host/signing_key.pem").write_text("signing dummy")
                (tree/"dl/secret.pem").write_text("download dummy")
                (tree/"key-build.pem").write_text("signing dummy")
                if previous:
                    try:
                        previous.cache_exclusions(tree,previous.roots_from(tree,kind))
                    except ValueError as exc:
                        assert str(exc)=="staged runtime contains excluded asset; cache save refused"
                    else:
                        raise AssertionError("old bug not reproduced")
                chunks=work/"chunks"
                chunks.mkdir()
                live=work/"live"
                live.mkdir()
                scratch=work/"scratch"
                scratch.mkdir()
                cache.pack(tree,chunks,"c"*64,kind,64*1024)
                cache.restore_local(live,chunks,scratch,"c"*64,kind,64*1024)
                restored=live/cache.PUBLIC_CA_PATH
                assert restored.read_bytes()==original.read_bytes()
                assert restored.is_file() and not restored.is_symlink() and restored.stat().st_nlink==1
                for rel in ("dl","bin","key-build.pem","build_dir/host/cert.pem",
                            "build_dir/host/signing_key.pem","staging_dir/target-x86_64_musl"):
                    assert not (live/rel).exists(),rel
                print("PASS:",platform,version,kind,expected,
                      "actual installed CA retained; other PEM, signing, dl and target excluded; old bug reproduced" if previous else "actual installed CA retained")
if __name__=="__main__":
    main()
