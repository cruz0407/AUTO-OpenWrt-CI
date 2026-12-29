import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("apt_guard", ROOT / "compile_script/apt-guard.py")
GUARD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GUARD)
UPDATE = GUARD.UPDATE
UP = ("--download-only", "-y", "full-upgrade")
DEPS = ("--download-only", "-y", "install", "ccache", "g++-multilib")
APPLY_UP = ("--no-download", "-y", "full-upgrade")
APPLY_DEPS = ("--no-download", "-y", "install", "ccache", "g++-multilib")


class AptGuard(unittest.TestCase):
    def sequence(self, responses, *, install_error=False):
        calls = []
        responses = iter(responses)

        def fetch(args, budget):
            calls.append(("fetch", args, budget))
            return next(responses)

        def install(args):
            calls.append(("install", args))
            if install_error:
                raise subprocess.CalledProcessError(100, args)

        def switch():
            calls.append(("switch",))

        try:
            GUARD.provision(["ccache", "g++-multilib"], fetch, install, switch)
        except (GUARD.GuardError, subprocess.CalledProcessError) as e:
            return calls, e
        return calls, None

    def test_healthy_preserves_original_operations(self):
        calls, err = self.sequence([(0, True)] * 3)
        self.assertIsNone(err)
        self.assertEqual(calls, [
            ("fetch", UPDATE, 300), ("fetch", UP, 900), ("install", APPLY_UP),
            ("fetch", DEPS, 900), ("install", APPLY_DEPS)])

    def test_only_slow_azure_download_is_retried(self):
        calls, err = self.sequence([(0, True), (0, True), (124, True), (0, False), (0, False)])
        self.assertIsNone(err)
        self.assertEqual(calls, [
            ("fetch", UPDATE, 300), ("fetch", UP, 900), ("install", APPLY_UP),
            ("fetch", DEPS, 900), ("switch",), ("fetch", UPDATE, 300),
            ("fetch", DEPS, 900), ("install", APPLY_DEPS)])

    def test_update_timeout_switches_once(self):
        calls, err = self.sequence([(124, True), (0, False), (0, False), (0, False)])
        self.assertIsNone(err)
        self.assertEqual(calls.count(("switch",)), 1)
        self.assertEqual(calls[:3], [("fetch", UPDATE, 300), ("switch",), ("fetch", UPDATE, 300)])

    def test_unknown_error_timeout_or_oom_never_switch(self):
        for rc, azure in [(100, True), (124, False), (137, True), (1, True)]:
            with self.subTest(rc=rc, azure=azure):
                calls, err = self.sequence([(0, True), (rc, azure)])
                self.assertIsNotNone(err)
                self.assertEqual(calls, [("fetch", UPDATE, 300), ("fetch", UP, 900)])

    def test_fallback_refresh_failure_does_not_install(self):
        calls, err = self.sequence([(0, True), (124, True), (100, False)])
        self.assertIsNotNone(err)
        self.assertEqual(calls[-2:], [("switch",), ("fetch", UPDATE, 300)])
        self.assertFalse(any(call[0] == "install" for call in calls))

    def test_second_timeout_aborts(self):
        calls, err = self.sequence([(124, True), (0, False), (124, True)])
        self.assertIsNotNone(err)
        self.assertEqual(calls.count(("switch",)), 1)
        self.assertFalse(any(call[0] == "install" for call in calls))

    def test_fallback_retry_failure_aborts(self):
        calls, err = self.sequence([(0, True), (124, True), (0, False), (124, False)])
        self.assertIsNotNone(err)
        self.assertEqual(calls.count(("switch",)), 1)
        self.assertFalse(any(call[0] == "install" for call in calls))

    def test_local_install_failure_never_retries_or_applies_second_phase(self):
        calls, err = self.sequence([(0, True), (0, True)], install_error=True)
        self.assertIsInstance(err, subprocess.CalledProcessError)
        self.assertEqual(calls[-1], ("install", APPLY_UP))
        self.assertNotIn(("switch",), calls)

    def test_original_dependency_files_and_no_flags(self):
        for platform in ("lede", "immortalwrt"):
            path = ROOT / "diy_part" / f"{platform}_dependence"
            self.assertEqual(GUARD.dependencies(path), path.read_text().split())
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "deps"
            p.write_text("ccache --allow-unauthenticated")
            with self.assertRaises(GUARD.GuardError):
                GUARD.dependencies(p)

    def test_exact_runner_mirror_switch_and_preserve_https(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "mirror"
            p.write_bytes(GUARD.AZURE + GUARD.HTTPS)
            p.chmod(0o644)
            GUARD.switch_mirror(p)
            self.assertEqual(p.read_bytes(), GUARD.HTTPS)
            self.assertEqual(p.stat().st_mode & 0o777, 0o644)

    def test_unknown_duplicate_malformed_or_already_switched_list_is_unchanged(self):
        for initial in (GUARD.HTTPS, GUARD.AZURE * 2 + GUARD.HTTPS,
                        GUARD.AZURE + GUARD.HTTPS + b"# unknown\n",
                        GUARD.AZURE.replace(b"priority:1", b"priority:2") + GUARD.HTTPS):
            with self.subTest(initial=initial), tempfile.TemporaryDirectory() as td:
                p = Path(td) / "mirror"
                p.write_bytes(initial)
                with self.assertRaises(GUARD.GuardError):
                    GUARD.switch_mirror(p)
                self.assertEqual(p.read_bytes(), initial)

    def test_symlink_hardlink_and_writable_list_refused(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "mirror"
            p.write_bytes(GUARD.AZURE + GUARD.HTTPS)
            link = Path(td) / "link"
            link.symlink_to(p)
            with self.assertRaises(OSError):
                GUARD.switch_mirror(link)
            link.unlink()
            link.hardlink_to(p)
            with self.assertRaises(GUARD.GuardError):
                GUARD.switch_mirror(p)
            link.unlink()
            p.chmod(0o666)
            with self.assertRaises(GUARD.GuardError):
                GUARD.switch_mirror(p)
            self.assertEqual(p.read_bytes(), GUARD.AZURE + GUARD.HTTPS)

    def test_actual_gnu_timeout_on_trickling_azure_fixture(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "fake-apt"
            p.write_text("#!/bin/sh\nwhile true; do echo 'Get:2 http://azure.archive.ubuntu.com/ubuntu jammy/main [1 B]'; sleep 0.15; done\n")
            p.chmod(0o755)
            with patch.object(GUARD, "SUDO", ()), patch.object(GUARD, "APT", (str(p),)):
                code, detected = GUARD.run_acquire(UP, 1)
            self.assertEqual(code, 124)
            self.assertTrue(detected)


if __name__ == "__main__":
    unittest.main()
