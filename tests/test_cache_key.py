import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cache_key", ROOT / "compile_script/cache-key.py")
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)
CCACHE_CONFIG = (
    '# CONFIG_DEVEL is not set\n'
    'CONFIG_CCACHE=y\n'
    'CONFIG_CCACHE_DIR=""\n'
    'CONFIG_TARGET_x86=y\n'
    'CONFIG_TARGET_x86_64=y\n'
    'CONFIG_TARGET_ARCH_PACKAGES="x86_64"\n'
)


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), "-c", "user.name=Fixture",
                                    "-c", "user.email=fixture@example.invalid", *args],
                                   stderr=subprocess.DEVNULL)


class KeyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "project"
        self.tree = self.project / "openwrt"
        self.tree.mkdir(parents=True)
        git(self.tree, "init", "-q")
        write(self.tree / "toolchain/gcc/Makefile", "VER=14\n")
        write(self.tree / "package/base-files/date.txt", "2026/12/24\n")
        git(self.tree, "add", ".")
        git(self.tree, "commit", "-qm", "upstream")
        write(self.tree / ".config", CCACHE_CONFIG)
        self.feed = self.tree / "feeds/small"
        self.feed.mkdir(parents=True)
        git(self.feed, "init", "-q")
        write(self.feed / "pkg/Makefile", "VER=1\n")
        git(self.feed, "add", ".")
        git(self.feed, "commit", "-qm", "feed")
        links = self.tree / "package/feeds/small"
        links.mkdir(parents=True)
        (links / "pkg").symlink_to("../../../feeds/small/pkg")
        write(self.project / "diy_part/mihomo/setup.sh", "echo setup\n")

    def keys(self, platform="lede", host="fixture-host",
             base_downloads="0" * 64, full_downloads="1" * 64):
        return cache.keys(self.tree, self.project, platform, "x86_64", host=host,
                          base_downloads=base_downloads, full_downloads=full_downloads)

    def test_build_output_does_not_pollute_keys(self):
        original = self.keys()
        for directory in cache.GENERATED - {".git"}:
            write(self.tree / directory / "testfile", "discarded data")
        self.assertEqual(original, self.keys())

    def test_platform_host_config_segregation(self):
        old = self.keys()
        for other in (self.keys("immortalwrt"), self.keys(host="other-host")):
            self.assertNotEqual(old[0], other[0])
            self.assertNotEqual(old[1], other[1])
            self.assertNotEqual(old[2], other[2])
        write(self.tree / ".config", CCACHE_CONFIG + "CONFIG_OPTION=y\n")
        self.assertNotEqual(old[0], self.keys()[0])
        self.assertNotEqual(old[1], self.keys()[1])

    def test_download_inventory_identity(self):
        old = self.keys()
        changed = self.keys(full_downloads="2" * 64)
        self.assertNotEqual(old[0], changed[0])
        self.assertEqual(old[1:], changed[1:])
        changed = self.keys(base_downloads="3" * 64)
        for previous, new in zip(old, changed):
            self.assertNotEqual(previous, new)
        with self.assertRaisesRegex(cache.argparse.ArgumentTypeError, "SHA-256"):
            self.keys(full_downloads="bad")

    def test_exact_upstream_feed_refs_and_dirty_content(self):
        old = self.keys()
        git(self.feed, "commit", "--allow-empty", "-qm", "ref change with same tree")
        changed = self.keys()
        self.assertNotEqual(old[0], changed[0])
        self.assertEqual(old[1:], changed[1:])
        write(self.feed / "pkg/new-untracked-overlay.js", "overlay\n")
        self.assertNotEqual(changed[0], self.keys()[0])
        changed = self.keys()
        write(self.feed / "pkg/Makefile", "VER=2\n")
        self.assertNotEqual(changed[0], self.keys()[0])
        changed = self.keys()
        git(self.tree, "commit", "--allow-empty", "-qm", "upstream ref moved")
        self.assertNotEqual(changed[1], self.keys()[1])
        self.assertNotEqual(changed[2], self.keys()[2])

    def test_date_recipe_compiler_overlay(self):
        old = self.keys()
        date = self.tree / "package/base-files/files/etc/openwrt_release"
        write(date, "DISTRIB_REVISION='[2026/12/24] abc'\n")
        old = self.keys()
        write(date, "DISTRIB_REVISION='[2026/12/25] abc'\n")
        self.assertNotEqual(old[0], self.keys()[0])
        self.assertEqual(old[1:], self.keys()[1:])
        old = self.keys()
        write(self.project / "diy_part/mihomo/setup.sh", "echo changed\n")
        self.assertNotEqual(old[0], self.keys()[0])
        old = self.keys()
        write(self.tree / "toolchain/gcc/Makefile", "VER=15\n")
        self.assertNotEqual(old[1], self.keys()[1])
        self.assertNotEqual(old[2], self.keys()[2])

    def test_link_target_and_permissions_change(self):
        old = self.keys()
        link = self.tree / "package/feeds/small/pkg"
        link.unlink()
        link.symlink_to("../../../feeds/small/other")
        self.assertNotEqual(old[0], self.keys()[0])
        old = self.keys()
        (self.feed / "pkg/Makefile").chmod(0o755)
        self.assertNotEqual(old[0], self.keys()[0])

    def test_fresh_timestamps_and_feed_metadata(self):
        old = self.keys()
        for path in self.tree.rglob("*"):
            if not path.is_symlink() and ".git" not in path.parts:
                os.utime(path, (1000000000, 1000000000))
        write(self.tree / "feeds/small.tmp/random-scan-output", "unrelated timestamp\n")
        (self.tree / "feeds/small.index").symlink_to("small.tmp/random-scan-output")
        self.assertEqual(old, self.keys())

    def test_independent_checkouts_same_workspace(self):
        expected = self.keys()
        archive = self.project / "old-openwrt"
        self.tree.rename(archive)
        subprocess.check_call(["git", "clone", "-q", "--no-hardlinks", str(archive), str(self.tree)])
        self.feed = self.tree / "feeds/small"
        self.feed.parent.mkdir()
        subprocess.check_call(["git", "clone", "-q", "--no-hardlinks", str(archive / "feeds/small"), str(self.feed)])
        write(self.tree / ".config", CCACHE_CONFIG)
        links = self.tree / "package/feeds/small"
        links.mkdir(parents=True)
        (links / "pkg").symlink_to("../../../feeds/small/pkg")
        self.assertEqual(expected, self.keys())

    def test_feature_feed_target_changes_base(self):
        (self.tree / "target").mkdir()
        (self.tree / "target/linux").symlink_to("../feeds/small/pkg")
        old = self.keys()
        write(self.feed / "pkg/Makefile", "VER=2\n")
        self.assertNotEqual(old[0], self.keys()[0])
        self.assertNotEqual(old[1], self.keys()[1])

    def test_reject_unretained_cache_config(self):
        write(self.tree / ".config", CCACHE_CONFIG.replace("CONFIG_CCACHE=y", "# CONFIG_CCACHE is not set"))
        with self.assertRaisesRegex(ValueError, "ccache"):
            self.keys()


class CompilerCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.script = ROOT / "compile_script/compiler-cache.sh"

    def test_enable_is_idempotent(self):
        write(self.root / "config/Config-devel.in", '\tconfig CCACHE\n\t\tbool "Use ccache" if DEVEL\n\tconfig CCACHE_DIR\n')
        write(self.root / ".config", '# CONFIG_DEVEL is not set\nCONFIG_CCACHE_DIR="/somewhere"\n# CONFIG_CCACHE is not set\nCONFIG_OTHER=y\n')
        for _ in range(2):
            subprocess.run(["bash", str(self.script), "enable"], cwd=self.root, check=True)
        config = (self.root / ".config").read_text()
        self.assertEqual(config.count("CONFIG_CCACHE=y"), 1)
        self.assertEqual(config.count('CONFIG_CCACHE_DIR=""'), 1)
        self.assertEqual(config.count("# CONFIG_DEVEL is not set"), 1)
        self.assertNotIn("CONFIG_DEVEL=y", config)
        self.assertIn('bool "Use ccache"\n', (self.root / "config/Config-devel.in").read_text())
        self.assertNotIn('if DEVEL', (self.root / "config/Config-devel.in").read_text())
        self.assertIn("CONFIG_OTHER=y", config)
        self.assertNotIn("/somewhere", config)

    def test_enable_rejects_upstream_drift(self):
        write(self.root / "config/Config-devel.in", '\tconfig CCACHE\n\t\tbool "Changed prompt" if DEVEL\n')
        write(self.root / ".config", '# CONFIG_DEVEL is not set\n')
        self.assertNotEqual(0, subprocess.run(["bash", str(self.script), "enable"], cwd=self.root).returncode)
        self.assertEqual((self.root / ".config").read_text(), '# CONFIG_DEVEL is not set\n')

    @unittest.skipUnless(shutil.which("ccache") and shutil.which("gcc"), "ccache + GCC unavailable")
    def test_real_cold_and_warm_compilation(self):
        write(self.root / ".config", CCACHE_CONFIG)
        env_file = self.root / "github_env"
        env = {**os.environ, "GITHUB_ENV": str(env_file)}
        subprocess.run(["bash", str(self.script), "init"], cwd=self.root, env=env, check=True)
        env.update(dict(line.split("=", 1) for line in env_file.read_text().splitlines()))
        env["CCACHE_DIR"] = str(self.root / ".ccache")
        env["CCACHE_COMPILERCHECK"] = "content"
        write(self.root / "source.c", "int main(void) { return 0; }\n")
        for _ in range(2):
            subprocess.run(["ccache", "gcc", "-c", "source.c", "-o", "source.o"],
                           cwd=self.root, env=env, check=True)
            (self.root / "source.o").unlink()
        stats = subprocess.check_output(["bash", str(self.script), "stats"], cwd=self.root,
                                        env=env, text=True)
        print(stats)
        raw = subprocess.check_output(["ccache", "--print-stats"], cwd=self.root, env=env, text=True)
        counters = {k: int(v) for k, v in (line.split() for line in raw.splitlines())}
        self.assertEqual(counters["cache_miss"], 1)
        self.assertEqual(counters.get("direct_cache_hit", 0) + counters.get("preprocessed_cache_hit", 0), 1)


if __name__ == "__main__":
    unittest.main()
