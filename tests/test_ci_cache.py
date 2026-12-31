import importlib.util
import io
import tarfile
import json
import os
import shutil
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

    def test_ca_path_unknown_digest_or_link_is_refused(self):
        ca = file(self.root, cache.PUBLIC_CA_PATH, "unknown certificate bytes")
        for mode in ("modified", "symlink", "hardlink", "directory"):
            with self.subTest(mode=mode):
                if ca.is_dir():
                    ca.rmdir()
                elif ca.exists() or ca.is_symlink():
                    ca.unlink()
                if mode == "modified":
                    ca.write_text("unknown certificate bytes")
                elif mode == "symlink":
                    source = file(self.root, "fixture-trusted-copy", "public fixture")
                    ca.symlink_to(source)
                elif mode == "hardlink":
                    source = file(self.root, "fixture-trusted-copy", "public fixture")
                    os.link(source, ca)
                else:
                    ca.mkdir()
                # Even matching bytes are insufficient for a symbolic/hard link.
                expected = cache.hash_file(self.root/"fixture-trusted-copy") if (self.root/"fixture-trusted-copy").exists() else "b"*64
                with patch.object(cache, "PUBLIC_CA_SHA256", {expected}):
                    with self.assertRaisesRegex(ValueError, "public CA path failed exact digest/type check"):
                        self.pack()
                self.assertFalse(any(self.out.iterdir()))

    def test_pem_literal_exclusion_and_fixed_path_allowance(self):
        content = "simulated public fixture"
        ca = file(self.root, cache.PUBLIC_CA_PATH, content)
        for secret in (
            "build_dir/host/cert.pem",
            "build_dir/host/private.PEM",
            "build_dir/host/private[foo].pem",
            "build_dir/host/with\\backslash.pem",
            "build_dir/host/path.pem/inside",
            "build_dir/host/key-build.pem",
            "build_dir/host/private.key",
            "build_dir/host/.ssh/id_ed25519",
        ):
            file(self.root, secret, "private fixture")
        with patch.object(cache, "PUBLIC_CA_SHA256", {cache.hash_file(ca)}):
            self.pack()
            self.restore()
        self.assertEqual((self.live/cache.PUBLIC_CA_PATH).read_text(), content)
        self.assertFalse((self.live/"build_dir/host/cert.pem").exists())
        self.assertFalse((self.live/"build_dir/host/private.PEM").exists())
        self.assertFalse((self.live/"build_dir/host/private[foo].pem").exists())
        self.assertFalse((self.live/"build_dir/host/with\\backslash.pem").exists())
        self.assertFalse((self.live/"build_dir/host/path.pem").exists())
        self.assertFalse((self.live/"build_dir/host/key-build.pem").exists())
        self.assertFalse((self.live/"build_dir/host/private.key").exists())
        self.assertFalse((self.live/"build_dir/host/.ssh").exists())

    def test_same_bytes_wrong_staged_path_and_no_sensitive_diagnostics(self):
        ca = file(self.root, cache.PUBLIC_CA_PATH, "public fixture")
        file(self.root, "staging_dir/host/etc/secret_name_do_not_log.pem", ca.read_text())
        with patch.object(cache, "PUBLIC_CA_SHA256", {cache.hash_file(ca)}):
            with self.assertRaisesRegex(ValueError, "unapproved PEM") as err:
                self.pack()
        self.assertNotIn("secret_name_do_not_log", str(err.exception))
        self.assertFalse(any(self.out.iterdir()))

    def test_refusal_summary_uses_only_fixed_labels(self):
        for entry in ("credentials", "signing_key_SENTINEL", "SENSITIVE.key", "SENSITIVE.PEM"):
            file(self.root, "staging_dir/host/PRIVATE/" + entry, "NONPUBLIC")
        with self.assertRaises(ValueError) as err:
            self.pack()
        self.assertEqual(str(err.exception).split("; classes=")[1],
                         "staging:host:P02,staging:host:P06,staging:host:P17,staging:host:PEM-casefold")
        for marker in ("SENTINEL", "SENSITIVE", "PRIVATE", "NONPUBLIC"):
            self.assertNotIn(marker, str(err.exception))

    def test_excluded_hardlink_cannot_leak_under_innocuous_alias(self):
        secret = file(self.root, "build_dir/host/secret.pem", "private fixture")
        os.link(secret, secret.with_name("innocent-looking.txt"))
        with self.assertRaisesRegex(ValueError, "excluded file has hard-link aliases"):
            self.pack()
        self.assertFalse(any(self.out.iterdir()))

    def test_restored_ca_digest_is_checked_independently(self):
        ca = file(self.root, cache.PUBLIC_CA_PATH, "public fixture")
        with patch.object(cache, "PUBLIC_CA_SHA256", {cache.hash_file(ca)}):
            self.pack()
        # Without the reviewed digest the valid archive itself is rejected;
        # the previous active tree remains unchanged.
        with self.assertRaisesRegex(ValueError, "public CA path failed exact digest/type check"):
            self.restore()
        self.assertFalse((self.live/cache.PUBLIC_CA_PATH).exists())
        self.assertTrue((self.live/"staging_dir/host/preflight").is_file())

    def cmake_fixture(self, *, duplicate=False, member_type=tarfile.REGTYPE, lede=False):
        path_name = cache.LEDE_CMAKE_PFX_PATH if lede else cache.CMAKE_PFX_PATH
        source_name = cache.LEDE_CMAKE_PFX_SOURCE if lede else cache.CMAKE_PFX_SOURCE
        member_name = cache.LEDE_CMAKE_PFX_MEMBER if lede else cache.CMAKE_PFX_MEMBER
        path = file(self.root, path_name, "reviewed public fixture")
        source = self.root/source_name
        with tarfile.open(source, "w:gz") as archive:
            for _ in range(2 if duplicate else 1):
                member = tarfile.TarInfo(member_name)
                member.type = member_type
                if member_type == tarfile.REGTYPE:
                    data = path.read_bytes()
                    member.size = len(data)
                    archive.addfile(member, io.BytesIO(data))
                else:
                    member.linkname = "other-member"
                    archive.addfile(member)
        return path, source

    def test_public_cmake_template_base_only_is_omitted_never_restored(self):
        path, source = self.cmake_fixture()
        with patch.object(cache, "CMAKE_PFX_SOURCE_SHA256", cache.hash_file(source)):
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.pack("full")
            self.assertFalse(any(self.out.iterdir()))
            self.pack("base")
            self.restore("base")
        self.assertTrue(path.is_file())
        self.assertFalse((self.live/cache.CMAKE_PFX_PATH).exists())
        self.assertTrue((self.live/"staging_dir/host/bin/make").is_file())
        self.assertFalse((self.live/"dl").exists())

    def test_public_cmake_template_wrong_bytes_or_archive_refused(self):
        path, source = self.cmake_fixture()
        with self.assertRaisesRegex(ValueError, "staging:host:P05"):
            self.pack("base")
        with patch.object(cache, "CMAKE_PFX_SOURCE_SHA256", cache.hash_file(source)):
            path.write_text("unapproved content")
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.pack("base")
            path.write_text("reviewed public fixture")
            source.unlink()
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.pack("base")
        self.assertFalse(any(self.out.iterdir()))

    def test_public_cmake_template_refuses_other_pfx_and_alias(self):
        path, source = self.cmake_fixture()
        with patch.object(cache, "CMAKE_PFX_SOURCE_SHA256", cache.hash_file(source)):
            wrong = file(self.root, "staging_dir/host/private/SENTINEL.pfx", path.read_text())
            with self.assertRaisesRegex(ValueError, "staging:host:P05") as err:
                self.pack("base")
            self.assertNotIn("SENTINEL", str(err.exception))
            wrong.unlink()
            os.link(path, path.with_name("innocent.txt"))
            with self.assertRaisesRegex(ValueError, "excluded file has hard-link aliases"):
                self.pack("base")
        self.assertFalse(any(self.out.iterdir()))

    def test_public_cmake_template_rejects_links_and_ancestor_symlinks(self):
        path, source = self.cmake_fixture()
        with patch.object(cache, "CMAKE_PFX_SOURCE_SHA256", cache.hash_file(source)):
            other = path.with_name("fixture.txt")
            path.rename(other)
            path.symlink_to(other)
            self.assertFalse(cache.verified_cmake_pfx_omission(self.root, cache.CMAKE_PFX_PATH))
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.pack("base")
            path.unlink()
            other.rename(path)
            actual = path.parent.with_name("actual")
            path.parent.rename(actual)
            path.parent.symlink_to(actual)
            self.assertFalse(cache.verified_cmake_pfx_omission(self.root, cache.CMAKE_PFX_PATH))
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.pack("base")
            path.parent.unlink()
            actual.rename(path.parent)
            elsewhere = source.with_name("fixture.tar.gz")
            source.rename(elsewhere)
            source.symlink_to(elsewhere)
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.pack("base")
            source.unlink()
            os.link(elsewhere, source)
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.pack("base")
        self.assertFalse(any(self.out.iterdir()))

    def test_public_cmake_template_rejects_duplicate_or_linked_members(self):
        for kwargs in ({"duplicate": True}, {"member_type": tarfile.SYMTYPE},
                       {"member_type": tarfile.LNKTYPE}):
            with self.subTest(kwargs=kwargs):
                _, source = self.cmake_fixture(**kwargs)
                with patch.object(cache, "CMAKE_PFX_SOURCE_SHA256", cache.hash_file(source)):
                    with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                        self.pack("base")
                self.assertFalse(any(self.out.iterdir()))

    def test_restore_never_allows_even_reviewed_cmake_pfx(self):
        _, source = self.cmake_fixture()
        with patch.object(cache, "CMAKE_PFX_SOURCE_SHA256", cache.hash_file(source)):
            # Simulate an archive that violates the producer's PFX exclusion.
            def malicious_exclusions(root, roots, *, base_save=False):
                return [x for x in original(root, roots, base_save=base_save)
                        if x != "--exclude=*.pfx"]
            original = cache.cache_exclusions
            with patch.object(cache, "cache_exclusions", malicious_exclusions):
                self.pack("base")
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.restore("base")
        self.assertTrue((self.live/"staging_dir/host/preflight").is_file())
        self.assertFalse((self.live/cache.CMAKE_PFX_PATH).exists())

    def test_lede_cmake_template_base_only_and_exact_binding(self):
        path, source = self.cmake_fixture(lede=True)
        with self.assertRaisesRegex(ValueError, "staging:host:P05"):
            self.pack("base")
        with patch.object(cache, "LEDE_CMAKE_PFX_SOURCE_SHA256", cache.hash_file(source)):
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.pack("full")
            path.write_text("tampered")
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.pack("base")
            path.write_text("reviewed public fixture")
            foreign = file(self.root, "staging_dir/host/private/SENTINEL.pfx", path.read_text())
            with self.assertRaisesRegex(ValueError, "staging:host:P05") as err:
                self.pack("base")
            self.assertNotIn("SENTINEL", str(err.exception))
            foreign.unlink()
            alias = path.with_name("innocent.txt")
            os.link(path, alias)
            with self.assertRaisesRegex(ValueError, "excluded file has hard-link aliases"):
                self.pack("base")
            alias.unlink()
            path.rename(alias)
            path.symlink_to(alias)
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.pack("base")
            path.unlink()
            alias.rename(path)
            self.assertFalse(any(self.out.iterdir()))
            self.pack("base")
            self.restore("base")
        self.assertTrue(path.is_file())
        self.assertFalse((self.live/cache.LEDE_CMAKE_PFX_PATH).exists())
        self.assertTrue((self.live/"staging_dir/host/bin/make").is_file())
        self.assertFalse((self.live/"dl").exists())

    def test_restore_never_allows_even_reviewed_lede_cmake_pfx(self):
        _, source = self.cmake_fixture(lede=True)
        with patch.object(cache, "LEDE_CMAKE_PFX_SOURCE_SHA256", cache.hash_file(source)):
            def malicious_exclusions(root, roots, *, base_save=False):
                return [x for x in original(root, roots, base_save=base_save)
                        if x != "--exclude=*.pfx"]
            original = cache.cache_exclusions
            with patch.object(cache, "cache_exclusions", malicious_exclusions):
                self.pack("base")
            with self.assertRaisesRegex(ValueError, "staging:host:P05"):
                self.restore("base")
        self.assertTrue((self.live/"staging_dir/host/preflight").is_file())
        self.assertFalse((self.live/cache.LEDE_CMAKE_PFX_PATH).exists())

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
