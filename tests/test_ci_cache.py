import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "compile_script/ci-cache.py"
spec = importlib.util.spec_from_file_location("ci_cache", SCRIPT)
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)
KEY = "a" * 64
CHUNK = 128


def file(root, name, data="fixture"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)
    return path


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "source"
        self.root.mkdir()
        self.out = Path(self.tmp.name) / "archive"
        self.out.mkdir()
        self.live = Path(self.tmp.name) / "live"
        self.live.mkdir()
        self.scratch = Path(self.tmp.name) / "scratch"
        self.scratch.mkdir()
        file(self.root, "build_dir/host/compiler.o", "compiled")
        file(self.root, "staging_dir/toolchain-x86_64/lib/libc.so")
        file(self.root, "build_dir/toolchain-x86_64/gcc.o")
        file(self.root, "staging_dir/host/bin/make")
        file(self.root, "staging_dir/host/bin/apk-mkndx")
        file(self.root, "build_dir/host/apk-tools-3.0.5/.built")
        file(self.root, "build_dir/host/apk-tools-3.0.5/build/apk-mkndx")
        file(self.root, "build_dir/target-x86_64_musl/zlib-1.3.1/apk-zlib/package")
        file(self.root, "dl/private.txt")
        file(self.root, "dl/private.pem")
        file(self.root, "dl/credential-dump.zip", "private zip fixture")
        file(self.root, "dl/nested/secret.tar.gz")
        file(self.root, "build_dir/hostpkg/pkgconf")
        file(self.root, "dl/public.tar.xz")
        file(self.root, "build_dir/target-x86_64_musl/zlib-1.3.1/.built")
        file(self.root, "build_dir/target-x86_64_musl/zlib-1.3.1/ipkg-install/lib/libz.a")
        file(self.root, "build_dir/target-x86_64_musl/zlib-1.3.1/ipkg-zlib/lib/libz.a")
        file(self.root, "build_dir/target-x86_64_musl/zlib-1.3.1/.pkgdir/zlib/value")
        file(self.root, "build_dir/target-x86_64_musl/linux-x86_64/certs/signing_key.pem")
        file(self.root, "build_dir/host/.ssh/id_rsa")
        file(self.root, "build_dir/target-x86_64_musl/zlib-1.3.1/test.key")
        file(self.root, "staging_dir/target-x86_64_musl/stamp/.zlib_installed")
        file(self.root, "bin/packages/zlib.apk")
        file(self.root, "key-build.pem")
        file(self.live, "staging_dir/host/preflight", "keep until commit")

    def pack(self, kind="full"):
        return cache.pack(self.root, self.out, KEY, kind, CHUNK)

    def restore(self, kind="full", key=KEY):
        cache.restore_local(self.live, self.out, self.scratch, key, kind, CHUNK)

    def test_full_allowlist(self):
        manifest = self.pack()
        self.assertGreater(len(manifest["chunks"]), 1)
        self.restore()
        self.assertTrue((self.live / "build_dir/host/compiler.o").is_file())
        self.assertTrue((self.live / "staging_dir/toolchain-x86_64/lib/libc.so").is_file())
        self.assertTrue((self.live / "build_dir/target-x86_64_musl/zlib-1.3.1/ipkg-install/lib/libz.a").is_file())
        for path in [
            "build_dir/target-x86_64_musl/zlib-1.3.1/ipkg-zlib",
            "build_dir/target-x86_64_musl/zlib-1.3.1/.pkgdir",
            "build_dir/target-x86_64_musl/zlib-1.3.1/apk-zlib",
            "build_dir/host/.ssh",
            "build_dir/target-x86_64_musl/zlib-1.3.1/test.key",
            "build_dir/target-x86_64_musl/linux-x86_64",
            "staging_dir/target-x86_64_musl", "bin", "key-build.pem",
        ]:
            self.assertFalse((self.live / path).exists(), path)
        self.assertTrue((self.live / "staging_dir/host/bin/make").is_file())
        self.assertTrue((self.live / "staging_dir/host/bin/apk-mkndx").is_file())
        self.assertTrue((self.live / "build_dir/host/apk-tools-3.0.5/build/apk-mkndx").is_file())
        self.assertFalse((self.live / "dl").exists())  # even public-looking ZIPs/tarballs

    def test_staged_sensitive_runtime_refuses_save(self):
        file(self.root, "staging_dir/host/etc/vendor/private.pem")
        with self.assertRaisesRegex(ValueError, "staged runtime"):
            self.pack()
        self.assertFalse(any(self.out.iterdir()))

    def test_base_only(self):
        self.pack("base")
        self.restore("base")
        self.assertFalse((self.live / "build_dir/target-x86_64_musl").exists())
        self.assertFalse((self.live / "build_dir/hostpkg").exists())
        self.assertFalse((self.live / "dl").exists())

    def test_restore_corrupt_chunk(self):
        manifest = self.pack()
        p = self.out / manifest["chunks"][0]["name"]
        data = p.read_bytes()
        p.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        with self.assertRaises(ValueError):
            self.restore()
        self.assertFalse((self.live / "build_dir").exists())

    def test_missing_chunk(self):
        manifest = self.pack()
        (self.out / manifest["chunks"][-1]["name"]).unlink()
        with self.assertRaises(ValueError):
            self.restore()
        self.assertTrue((self.live / "staging_dir/host/preflight").is_file())

    def test_mismatch(self):
        self.pack()
        with self.assertRaises(ValueError):
            self.restore(key="b"*64)
        self.assertFalse((self.live / "build_dir").exists())

    def test_bad_compressed_archive_with_updated_hash(self):
        manifest = self.pack()
        part = self.out / manifest["chunks"][0]["name"]
        part.write_bytes(b"!" * part.stat().st_size)
        manifest["chunks"][0]["sha256"] = cache.hash_file(part)
        (self.out / "cache.json").write_text(json.dumps(manifest))
        with self.assertRaises(RuntimeError):
            self.restore()
        self.assertTrue((self.live / "staging_dir/host/preflight").is_file())
        self.assertFalse((self.live / "build_dir").exists())

    def test_incomplete_toolchain_roots(self):
        import shutil
        shutil.rmtree(self.root / "build_dir/toolchain-x86_64")
        with self.assertRaisesRegex(ValueError, "toolchain"):
            self.pack()

    def test_tar_symlink_traversal_rejected(self):
        import io
        import subprocess
        import tarfile

        protected = Path(self.tmp.name) / "protected"
        protected.mkdir()
        victim = file(protected, "victim", "untouched")
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w") as tar:
            link = tarfile.TarInfo("build_dir/host/link")
            link.type = tarfile.SYMTYPE
            link.linkname = str(protected)
            tar.addfile(link)
            attack = tarfile.TarInfo("build_dir/host/link/victim")
            attack.size = 9
            tar.addfile(attack, io.BytesIO(b"corrupted"))
        # Simulate manifest/digest recomputation too, not just bit rot.
        z = subprocess.run(["zstd", "-c"], input=raw.getvalue(),
                           stdout=subprocess.PIPE, check=True).stdout
        part = self.out / "chunk-0000"
        part.write_bytes(z)
        manifest = dict(schema=cache.SCHEMA, key=KEY, kind="base", chunk_bytes=1024,
                        roots=["build_dir/host", "build_dir/toolchain-x86_64",
                               "staging_dir/host", "staging_dir/toolchain-x86_64"],
                        chunks=[dict(name=part.name, size=part.stat().st_size,
                                     sha256=cache.hash_file(part))])
        (self.out / "cache.json").write_text(json.dumps(manifest))
        with self.assertRaises((RuntimeError, ValueError)):
            cache.restore_local(self.live, self.out, self.scratch, KEY, "base", 1024)
        self.assertEqual(victim.read_text(), "untouched")
        self.assertFalse((self.live / "build_dir").exists())

    def test_failed_producer(self):
        with self.assertRaises(RuntimeError):
            cache.pipeline([["sh", "-c", "printf partial; exit 7"],
                            ["split", "-b", "128", "-", str(self.out / "chunk-")]])
        self.assertFalse((self.out / "cache.json").exists())

    def test_rollback_after_partial_move(self):
        self.pack()
        (self.live / "staging_dir/toolchain-x86_64").symlink_to(self.root / "dl")
        file(self.live, "build_dir/host/original", "must survive")
        with self.assertRaises(ValueError):
            self.restore()
        self.assertEqual((self.live / "build_dir/host/original").read_text(), "must survive")
        self.assertFalse((self.live / "build_dir/host/compiler.o").exists())
        self.assertTrue((self.live / "staging_dir/toolchain-x86_64").is_symlink())

    def test_newest_success_priority_and_attempt(self):
        tags = [f"base-{KEY}-r999-a1", f"full-{KEY}-r9-a10", f"full-{KEY}-r9-a2",
                f"full-{KEY}-r100-a1", f"full-{'b'*64}-r555-a1", "latest"]
        self.assertEqual(cache.candidates(tags, KEY), [tags[3], tags[1], tags[2], tags[0]])

    def test_compatible_base_key_after_full_key_changes(self):
        base_key = "b" * 64
        old_full = "c" * 64
        tags = [f"full-{old_full}-r9-a1", f"base-{base_key}-r9-a1",
                f"base-{old_full}-r10-a1", f"full-{KEY}-r2-a1"]
        self.assertEqual(cache.candidates(tags, KEY, base_key), [tags[3], tags[1]])
        self.assertEqual(cache.candidates(tags[:3], KEY, base_key), [tags[1]])
        self.assertEqual(cache.candidates(tags[:3], KEY, "d"*64), [])

    def test_newer_publish_not_overwritten(self):
        args = type("Args", (), dict(repo="ghcr.io/example/test", kind="full", key=KEY,
                    run=7, attempt=1, root=self.root))
        with patch.object(cache, "registry_tags", return_value=[f"full-{KEY}-r8-a1"]), \
             patch.object(cache, "pack", side_effect=AssertionError("must not pack")):
            cache.save_remote(args)


if __name__ == "__main__":
    unittest.main()
