"""Run with a pristine small@b4758c6 tree and a host ucode binary:
python3 tests/mihomo_concord_smoke.py /path/to/small /path/to/ucode
No router, network, real services, or system binaries are changed.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ASSETS = Path(__file__).resolve().parents[1] / 'diy_part/mihomo'
SOURCE = Path(sys.argv[1]).resolve()
UCODE = sys.argv[2]
RPC = 'luci-app-clashoo/root/usr/share/rpcd/ucode/luci.clashoo'
INIT = 'clashoo/files/etc/init.d/clashoo'
SHARE = 'clashoo/files/usr/share/clashoo/'
FILES = re.findall(r'^diff --git a/(\S+) b/', (ASSETS/'isolate.patch').read_text(), re.M)
FILES += [SHARE + 'runtime/concord.sh', SHARE + 'runtime/concord_stage.uc']


def run(cmd, root, ok=True, env=None):
    r = subprocess.run(cmd, cwd=root, env=env, text=True, capture_output=True)
    assert (r.returncode == 0) == ok, (cmd, r.returncode, r.stdout, r.stderr)
    return r.stdout


def executable(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('#!/bin/sh\n' + body)
    path.chmod(0o755)


def fixture(root):
    feed = root/'feeds/small'
    for name in FILES:
        dst = feed/name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SOURCE/name, dst)
    for pkg in ('clashoo', 'luci-app-clashoo', 'luci-app-fchomo'):
        dst = root/'package/feeds/small'/pkg
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.symlink_to(feed/pkg)
    executable(root/'scripts/feeds', '[ "$*" = "update -i small" ]\n')
    return feed


def setup(root, ok=True):
    run(['bash', str(ASSETS/'setup.sh')], root, ok)


def digest_tree(feed):
    return {p.relative_to(feed): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in feed.rglob('*') if p.is_file()}


def selection_checks(root, feed):
    # Extract the actual shell functions, binding only their filesystem
    # paths and UCI/PATH dependencies to private fixtures.
    init = (feed/INIT).read_text()
    funcs = '\n'.join(re.search(r'^' + name + r'\(\) \{\n.*?^\}', init, re.M | re.S)[0]
                      for name in ('selected_mihomo_binary', '_detect_selected_core', '_mihomo_stable_binary',
                                   '_detect_core', '_core_candidates'))
    def relocate(s):
        return re.sub(r'/(usr/share/clashoo|usr/libexec/clashoo|etc/clashoo)(?=/)', str(root) + r'/\1', s)
    stable = root/'usr/libexec/clashoo/mihomo-stable'
    manual = root/'usr/share/clashoo/bin/mihomo-stable'
    concord = manual.with_name('concord')
    alpha = manual.with_name('mihomo-alpha')
    smart = manual.with_name('mihomo-smart')
    initcmd = root/'init-clashoo'
    executable(initcmd, 'CONCORD_BIN=' + str(concord) + '\n' + relocate(funcs) + '\ncmd="$1"; shift; "$cmd" "$@"\n')
    bindir = root/'mockbin'
    executable(bindir/'uci', 'printf "%s\\n" "$CORE"\n')
    for p in (stable, concord, alpha, smart, bindir/'mihomo', bindir/'clash-meta', bindir/'clash'):
        executable(p, 'echo "$0|$*" >>"$AUDIT"; [ "$0" = "$EXPECTED" ] && [ "$1" = -t ] && [ -f "$3" ]\n')
    # Substitute yq at its boundary, not the patched shell entry or test call.
    executable(bindir/'yq', 'case "$1" in -n) echo "mode: rule";; e) cat "$3";; *) exit 2;; esac\n')
    merge = root/'template-merge'
    s = (feed/(SHARE + 'update/template_merge.sh')).read_text()
    merge.write_text(s.replace('/tmp/', str(root) + '/').replace('/etc/init.d/clashoo', str(initcmd)))
    for name in ('subscription', 'template'):
        (root/name).write_text('mode: rule\n')
    log = root/'called'; output = root/'out'
    for mode, runtime, expected in [('6', concord, stable), ('2', stable, stable), ('3', alpha, alpha), ('1', smart, smart)]:
        env = dict(os.environ, PATH=str(bindir) + ':' + os.environ['PATH'], CORE=mode,
                   AUDIT=str(log), EXPECTED=str(expected))
        assert run([str(initcmd), 'selected_mihomo_binary'], root, env=env).strip() == str(runtime)
        log.write_text('')
        run(['sh', str(merge), 'subscription', 'template', str(output)], root, env=env)
        calls = log.read_text().splitlines()
        assert len(calls) == 1 and calls[0].startswith(str(expected) + '|-t -f '), calls
        assert output.read_text() == 'mode: rule\n'
    stable.unlink()
    log.write_text('')
    output.write_text('prior output\n')
    env.update(CORE='6', EXPECTED=str(concord))
    run(['sh', str(merge), 'subscription', 'template', str(output)], root, ok=False, env=env)
    assert not log.read_text() and output.read_text() == 'prior output\n'
    print('PASS shell template entry: Concord/stable/alpha/smart; absent validator fails without overwriting output')


def rpc_checks(root, feed):
    text = (feed/RPC).read_text()
    start = text.index("let _core_bin = find_binary_for_family('mihomo');")
    stop = text.index('\nif (set_active)', start)
    # Execute the exact RPC preflight block in real ucode; emulate only
    # external command execution, filesystem inspection and core discovery.
    script = root/'case.uc'
    script.write_text("""let commands = [];
function find_binary_for_family(f) { return getenv('FOUND'); }
function get_core_channel(f) { return getenv('CHANNEL'); }
function selected_mihomo_stable() { return getenv('STABLE'); }
function shell_quote(s) { return "'" + s + "'"; }
function readfile(p) { return 'rejected'; }
function system(cmd) { push(commands, cmd); return (index(cmd, ' -t -d ') >= 0 && getenv('REJECT') == '1') ? 1 : 0; }
function test() { let out_path = '/tmp/test.yaml';
""" + text[start:stop] + "\nreturn {success:true};\n}\nprint(sprintf('%J', {result:test(), calls:commands}));\n")
    concord = '/usr/share/clashoo/bin/concord'
    stable = '/usr/libexec/clashoo/mihomo-stable'
    alpha = '/usr/share/clashoo/bin/mihomo-alpha'
    for found, channel, available, reject, success, expected in [
        (concord,'concord',stable,False,True,stable), ('','concord',stable,False,True,stable),
        (concord,'concord','',False,False,None), (concord,'concord',stable,True,False,stable),
        (alpha,'concord',stable,False,True,alpha), (stable,'stable',stable,False,True,stable)]:
        env = dict(os.environ, FOUND=found, CHANNEL=channel, STABLE=available, REJECT=str(int(reject)))
        data = json.loads(run([UCODE, str(script)], root, env=env))
        assert data['result']['success'] == success, data
        validations = [c for c in data['calls'] if ' -t -d ' in c]
        assert len(validations) == int(expected is not None), data
        if expected:
            assert validations[0].startswith("'" + expected + "' -t -d /etc/clashoo -f '/tmp/test.yaml'"), data
        assert not any(concord in cmd for cmd in data['calls']), data
        if not success:
            assert any(cmd.startswith("rm -f '/tmp/test.yaml'") for cmd in data['calls']), data
    print('PASS real ucode RPC preflight: Concord, missing/rejecting validator, unchanged running-core priority')


with tempfile.TemporaryDirectory() as d:
    base = Path(d)
    root = base/'clean'; feed = fixture(root)
    setup(root)
    before = digest_tree(feed)
    setup(root)
    assert digest_tree(feed) == before
    selection_checks(root, feed)
    rpc_checks(root, feed)
    for name, change in [(RPC, 'global-rpc-path'), (RPC, 'extra-rpc-command'), (INIT, 'init-dir'),
                         (SHARE+'runtime/concord.sh', 'stager'), (SHARE+'update/core_download.sh', 'downloader'),
                         (SHARE+'runtime/concord_stage.uc', 'missing'), (INIT, 'partial')]:
        root = base/change; feed = fixture(root)
        p = feed/name; s = p.read_text()
        if change == 'global-rpc-path':
            assert s.count("const CONCORD_BINARY = '/usr/share/clashoo/bin/concord';") == 1
            p.write_text(s.replace("const CONCORD_BINARY = '/usr/share/clashoo/bin/concord';",
                                   "const CONCORD_BINARY = '/usr/bin/concord';"))
        elif change == 'init-dir':
            p.write_text(s.replace('CONCORD_BIN="/usr/share/clashoo/bin/concord"', 'CONCORD_BIN="/usr/bin/concord"'))
            assert p.read_text() != s
        elif change == 'missing':
            p.unlink()
        elif change == 'partial':
            shutil.copy2(base/'clean/feeds/small'/INIT, p)
        else:
            p.write_text(s + '\n// unreviewed change\n')
        before = digest_tree(feed)
        setup(root, ok=False)
        assert digest_tree(feed) == before, change
        print('PASS refused without mutation:', change)
