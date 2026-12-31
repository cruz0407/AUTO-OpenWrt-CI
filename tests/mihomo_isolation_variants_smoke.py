"""Offline regression using original files from small pre/post 81402cc.
Usage: python3 tests/mihomo_isolation_variants_smoke.py OLD_TREE NEW_TREE
The trees need only the files named in isolate.patch.
"""
from pathlib import Path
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
assert len(sources) == 2
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    results = []
    for variant, source in zip(('old', 'new'), sources):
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
    assert results[0] == results[1], 'isolated old/new outputs differ'

    for label, source, target, original, modified in (
        ('unknown-fchomo', sources[1], 'luci-app-fchomo/Makefile', b'$(INSTALL_DATA) "$$src"', b'$(CP) "$$src"'),
        ('unknown-clashoo', sources[1], 'clashoo/Makefile', b'PROVIDES:=mihomo clash-meta', b'PROVIDES:=mihomo clash-meta other'),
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

    root = base / 'partial'
    feed = fixture(root, sources[1])
    run('git', 'apply', '--exclude=luci-app-fchomo/Makefile', str(patch), cwd=feed)
    before = contents(feed)
    assert setup(root, ok=False).returncode != 0
    assert contents(feed) == before
    print('PASS partial application: refused without mutation')
    root = base / 'wrong-recipe'
    feed = fixture(root, sources[1])
    link = root / 'package/feeds/small/luci-app-fchomo'
    link.unlink()
    link.symlink_to(feed / 'clashoo')
    before = contents(feed)
    assert setup(root, ok=False).returncode != 0
    assert contents(feed) == before
    print('PASS wrong active recipe: refused without mutation')

    # A later Clashoo hunk must survive when it appears after FCHomo.
    root = base / 'future-clashoo-hunk'
    feed = fixture(root, sources[1])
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
