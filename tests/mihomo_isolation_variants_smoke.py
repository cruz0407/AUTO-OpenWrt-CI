"""Offline regression using actual original files from three small revisions.
Usage: python3 tests/mihomo_isolation_variants_smoke.py OLD_TREE TWO_DOLLAR_TREE FOUR_DOLLAR_TREE
The trees need only the files named in isolate.patch.
"""
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile

assets = Path(__file__).resolve().parents[1] / 'diy_part/mihomo'
patch = assets / 'isolate.patch'
paths = re.findall(r'^diff --git a/(\S+) b/', patch.read_text(), re.M)


def run(*args, cwd, ok=True):
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
    if ok and result.returncode:
        raise AssertionError(result.stdout + result.stderr)
    return result


def fixture(root, source):
    feed = root / 'feeds/small'
    for path in paths:
        p = feed / path
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / path, p)
    for pkg in ('clashoo', 'luci-app-clashoo', 'luci-app-fchomo'):
        link = root / 'package/feeds/small' / pkg
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(feed / pkg, target_is_directory=True)
    script = root / 'scripts/feeds'
    script.parent.mkdir()
    script.write_text('#!/bin/sh\n[ "$*" = "update -i small" ]\n')
    script.chmod(0o755)
    return feed


def setup(root, ok=True):
    return run('bash', str(assets / 'setup.sh'), cwd=root, ok=ok)


def contents(feed):
    return {name: (feed / name).read_bytes() for name in paths}


sources = [Path(p).resolve() for p in sys.argv[1:]]
assert len(sources) == 3
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    results = []
    for variant, source in zip(('old', 'new', 'latest'), sources):
        root = base / variant
        feed = fixture(root, source)
        forward = run('git', 'apply', '--check', str(patch), cwd=feed, ok=False)
        assert (forward.returncode == 0) == (variant == 'old')
        setup(root)
        run('git', 'apply', '--reverse', '--check', str(patch), cwd=feed)
        installed = contents(feed)
        setup(root)
        assert contents(feed) == installed, 'second setup changed patches'
        for name in ('md5-lite.min.js', 'prepare-assets.py'):
            assert (feed / 'luci-app-fchomo' / name).read_bytes() == (assets / name).read_bytes()
        assert (feed / 'luci-app-fchomo/js-md5-LICENSE.txt').read_bytes() == (assets / 'LICENSE.txt').read_bytes()
        for path in paths:
            if path.endswith('.sh') or '/init.d/' in path:
                run('sh', '-n', str(feed / path), cwd=feed)
        recipe = installed['luci-app-fchomo/Makefile']
        assert b'PKG_UNPACK=/usr/bin/python3' in recipe
        assert b'HM_MD5_LINK' not in recipe and b'Build/Prepare/luci-app-fchomo' not in recipe
        results.append(installed)
        print(f'PASS {variant}: real setup, reverse check, idempotent, vendored assets, shell syntax')
    assert results[0] == results[1] == results[2], 'isolated old/new/latest outputs differ'

    for label, source, target, original, modified in (
        ('unknown-fchomo', sources[1], 'luci-app-fchomo/Makefile', b'$(INSTALL_DATA) "$$src"', b'$(CP) "$$src"'),
        ('unknown-clashoo', sources[2], 'clashoo/Makefile', b'PROVIDES:=mihomo clash-meta', b'PROVIDES:=mihomo clash-meta other'),
    ):
        root = base / label
        feed = fixture(root, source)
        p = feed / target
        raw = p.read_bytes()
        assert raw.count(original) == 1
        p.write_bytes(raw.replace(original, modified))
        before = contents(feed)
        assert setup(root, ok=False).returncode != 0
        assert contents(feed) == before, f'{label}: partial patch application'
        assert not (feed / 'luci-app-fchomo/prepare-assets.py').exists()
        print(f'PASS {label}: refused without mutation')

    # Preserve known inert metadata and local context instead of matching
    # the entire upstream Makefile hash. Keep all other bytes unchanged.
    root = base / 'benign-metadata'
    feed = fixture(root, sources[2])
    recipe_path = feed / 'luci-app-fchomo/Makefile'
    original = recipe_path.read_bytes()
    changed = original.replace(b'LUCI_TITLE:=FullCombo Shark! supplies flexible customization of mihomo on OpenWrt.',
                               b'LUCI_TITLE:=FullCombo Shark! new release.')
    changed = changed.replace(b'HM_MD5_LINK:=', b'# Independent preparation note\n\nHM_MD5_LINK:=')
    changed = changed.replace(b'PKG_NAME:=luci-app-fchomo\n',
                              b'PKG_NAME:=luci-app-fchomo\nPKG_VERSION:=26.12.31+new\nPKG_RELEASE:=2\n')
    recipe_path.write_bytes(changed)
    setup(root)
    prepared = recipe_path.read_bytes()
    assert b'FullCombo Shark! new release.' in prepared
    assert b'PKG_VERSION:=26.12.31+new\nPKG_RELEASE:=2\n' in prepared
    assert b'# Independent preparation note\n\n' in prepared
    assert b'HM_MD5_LINK' not in prepared and b'Build/Prepare/luci-app-fchomo' not in prepared
    setup(root)
    assert recipe_path.read_bytes() == prepared
    print('PASS benign metadata/context drift: preserved, normalized, idempotent')

    def move_prepare(data, after_marker):
        block = re.search(rb'(?ms)^HM_MD5_LINK:=.*?^endef\n', data).group()
        stripped = data.replace(block, b'', 1)
        assert stripped.count(after_marker) == 1
        return stripped.replace(after_marker, after_marker + block, 1)

    # Do not accept arbitrary commands disguised as metadata or changes
    # outside the targeted prep block, additional hooks or overrides.
    negative = {
        'prepare-inside-conffiles': lambda b: move_prepare(b,b'define Package/luci-app-fchomo/conffiles\n'),
        'prepare-inside-postinst': lambda b: move_prepare(b,b'define Package/luci-app-fchomo/postinst\n'),
        'prepare-after-include': lambda b: move_prepare(b,b'include $(TOPDIR)/feeds/luci/luci.mk\n'),
        'mixed-dollar': lambda b: b.replace(b'$$$$src";', b'$$src";', 1),
        'unknown-hook': lambda b: b.replace(b'$(INSTALL_DATA) "$$$$src"',b'$(CP) "$$$$src"'),
        'duplicate-unpack': lambda b: b + b'override PKG_UNPACK=malicious\n',
        'extra-prepare-hook': lambda b: b + b'define Build/Prepare\n\t@false\nendef\n',
        'extra-install-hook': lambda b: b + b'define Build/Install\n\t@false\nendef\n',
        'extra-md5-write': lambda b: b + b'$(shell touch htdocs/luci-static/resources/fchomo/md5.js)\n',
        'unsafe-metadata': lambda b: b + b'PKG_VERSION:=$(shell false)\n',
        'duplicate-metadata': lambda b: b + b'LUCI_TITLE:=duplicate\n',
        'unknown-include': lambda b: b + b'include malicious.mk\n',
        'altered-postinst': lambda b: b.replace(b'# openwrt version check',b'false\n# openwrt version check'),
        'altered-dependency': lambda b: b.replace(b'+mihomo ',b'+clashoo '),
        'comment-continuation': lambda b: b.replace(b'include $(TOPDIR)/rules.mk',b'# swallow include \\\ninclude $(TOPDIR)/rules.mk'),
    }
    for label, mutate in negative.items():
        root = base / label
        feed = fixture(root, sources[2])
        f = feed / 'luci-app-fchomo/Makefile'
        old_bytes = f.read_bytes(); new_bytes = mutate(old_bytes)
        assert new_bytes != old_bytes, label
        f.write_bytes(new_bytes)
        before = contents(feed)
        assert setup(root, ok=False).returncode != 0, label
        assert contents(feed) == before, label
        assert not (feed / 'luci-app-fchomo/prepare-assets.py').exists(), label
        print(f'PASS {label}: refused without mutation')

    root = base / 'partial'
    feed = fixture(root, sources[2])
    run('git', 'apply', '--exclude=luci-app-fchomo/Makefile', str(patch), cwd=feed)
    before = contents(feed)
    assert setup(root, ok=False).returncode != 0
    assert contents(feed) == before
    print('PASS partial application: refused without mutation')
    root = base / 'partial-recipe-only'
    feed = fixture(root, sources[2])
    (feed / 'luci-app-fchomo/Makefile').write_bytes(results[2]['luci-app-fchomo/Makefile'])
    before = contents(feed)
    assert setup(root, ok=False).returncode != 0
    assert contents(feed) == before
    print('PASS partial FCHomo-only application: refused without mutation')

    root = base / 'wrong-vendor'
    feed = fixture(root, sources[2])
    bad_assets = base / 'bad-assets'; shutil.copytree(assets, bad_assets)
    (bad_assets / 'md5-lite.min.js').write_bytes(b'tampered')
    before = contents(feed)
    assert run('bash', str(bad_assets / 'setup.sh'), cwd=root, ok=False).returncode != 0
    assert contents(feed) == before
    print('PASS wrong pinned vendor: refused without mutation')

    root = base / 'hardlinked-recipe'
    feed = fixture(root, sources[2])
    recipe_path = feed / 'luci-app-fchomo/Makefile'
    os.link(recipe_path, recipe_path.with_name('Makefile-alias'))
    before = contents(feed)
    assert setup(root, ok=False).returncode != 0
    assert contents(feed) == before
    print('PASS hardlinked recipe: refused without mutation')

    root = base / 'symlinked-recipe'
    feed = fixture(root, sources[2])
    recipe_path = feed / 'luci-app-fchomo/Makefile'
    actual = recipe_path.with_name('Makefile-real')
    recipe_path.rename(actual); recipe_path.symlink_to(actual)
    before = contents(feed)
    assert setup(root, ok=False).returncode != 0
    assert contents(feed) == before
    print('PASS symlinked recipe: refused without mutation')

    root = base / 'wrong-recipe'
    feed = fixture(root, sources[2])
    link = root / 'package/feeds/small/luci-app-fchomo'
    link.unlink()
    link.symlink_to(feed / 'clashoo')
    before = contents(feed)
    assert setup(root, ok=False).returncode != 0
    assert contents(feed) == before
    print('PASS wrong active recipe: refused without mutation')

    # A later Clashoo hunk must survive when it appears after FCHomo.
    root = base / 'future-clashoo-hunk'
    feed = fixture(root, sources[2])
    future_assets = base / 'future-assets'
    shutil.copytree(assets, future_assets)
    future_patch = future_assets / 'isolate.patch'
    with future_patch.open('a') as f:
        f.write('diff --git a/clashoo/future-marker b/clashoo/future-marker\n'
                'new file mode 100644\n'
                '--- /dev/null\n+++ b/clashoo/future-marker\n'
                '@@ -0,0 +1 @@\n+test-marker\n')
    run('bash', str(future_assets / 'setup.sh'), cwd=root)
    assert (feed / 'clashoo/future-marker').read_text() == 'test-marker\n'
    run('git', 'apply', '--reverse', '--check', str(future_patch), cwd=feed)
    print('PASS future Clashoo hunk after FCHomo: retained verbatim')
