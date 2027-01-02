"""Run against original and locally integrated small recipes; no router or network."""
from pathlib import Path
import base64, gzip, hashlib, os, re, shutil, subprocess, sys, tempfile

root = Path(__file__).resolve().parents[1]
assets = root / 'diy_part/mihomo'
feed = Path(sys.argv[1]).resolve()
def sh(*args, cwd=None, ok=True):
    return subprocess.run(args, cwd=cwd, text=True, capture_output=True, check=ok)

with tempfile.TemporaryDirectory() as temp:
    sandbox = Path(temp)
    t = sandbox / 'feeds/small'
    patch = str(assets / 'isolate.patch')
    files = re.findall(r'^diff --git a/(\S+) b/',Path(patch).read_text(), re.M)
    for pkg in ('clashoo', 'luci-app-clashoo', 'luci-app-fchomo'):
        shutil.copytree(feed/pkg, t/pkg, symlinks=True)
        link = sandbox / 'package/feeds/small' / pkg
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(t/pkg, target_is_directory=True)
    for f in files:
        p=t/f
        p.write_bytes(subprocess.check_output(['git','-C',str(feed),'show','HEAD:'+f]))
    script = sandbox / 'scripts/feeds'
    script.parent.mkdir()
    script.write_text('#!/bin/sh\n[ "$*" = "update -i small" ]\n')
    script.chmod(0o755)
    sh('bash',str(assets/'setup.sh'),cwd=sandbox)
    # Independent reverse check: on 1.34 the exact private Concord anchor
    # precedes the unchanged SINGBOX declaration. Never use --unidiff-zero.
    if "const CONCORD_BINARY =" in (t/'luci-app-clashoo/root/usr/share/rpcd/ucode/luci.clashoo').read_text():
        alt = sandbox/'reverse-concord.patch'
        text = Path(patch).read_text()
        anchor = " const SINGBOX_BIN_DIR = '/usr/share/clashoo/bin';\n"
        assert text.count(anchor) == 1
        alt.write_text(text.replace(anchor, " const CONCORD_BINARY = '/usr/share/clashoo/bin/concord';\n"))
        patch = str(alt)
    sh('git','apply','--reverse','--check',patch,cwd=t)
    first = {f:(t/f).read_bytes() for f in files}
    sh('bash',str(assets/'setup.sh'),cwd=sandbox)
    assert first == {f:(t/f).read_bytes() for f in files}
    for f in files:
        if 'init.d' in f or f.endswith('.sh'): sh('sh','-n',str(t/f))
    m=(t/'clashoo/Makefile').read_text()
    assert 'PROVIDES:=' not in m and '$(1)/usr/bin/clash-meta' not in m
    assert m.count('$(1)/usr/bin/mihomo') == 1
    for f in files:
        if f.startswith('clashoo/files/') or f.startswith('luci-app-clashoo/'):
            assert not re.search(r'/usr/bin/(?:mihomo|clash-meta|smart|clash)(?:[^-/\w]|$)', (t/f).read_text()), f
    assert 'clashoo|luci) finish 1' in (t/'clashoo/files/usr/share/clashoo/update/component_update.sh').read_text()
    # Exercise the actual package install stanza (substitute only the compiled Go payload).
    stanza=m.split('define Package/clashoo/install\n')[1].split('\nendef')[0]
    stage=t/'package'; stage.mkdir()
    recipe='\n'.join(['INSTALL_DIR=install -d','INSTALL_BIN=install -m755','INSTALL_CONF=install -m600',
        'INSTALL_DATA=install -m644','CP=cp -a','RM=rm -f',
        'define GoPackage/Package/Install/Bin','mkdir -p $(1)/usr/bin; touch $(1)/usr/bin/mihomo','endef',
        'define install_test',stanza,'endef','all:','\t$(call install_test,'+str(stage)+')',''])
    mk=t/'stage.mk';mk.write_text(recipe); sh('make','-f',str(mk),cwd=t/'clashoo')
    assert (stage/'usr/libexec/clashoo/mihomo-stable').is_file()
    assert not list((stage/'usr/bin').iterdir())
    assert (stage/'etc/init.d/clashoo').read_bytes()==(t/'clashoo/files/etc/init.d/clashoo').read_bytes()
    pkg=t/'luci-app-fchomo'
    prepare=(pkg/'Makefile').read_text()
    assert 'PKG_UNPACK=/usr/bin/python3' in prepare
    assert 'HM_MD5_LINK' not in prepare and 'Build/Prepare/luci-app-fchomo' not in prepare
    build=t/'build';shutil.copytree(pkg/'htdocs',build/'htdocs',symlinks=True)
    # Execute the real patched Makefile's PKG_UNPACK expansion, rather
    # than directly invoking a guessed Python command. Only the generic
    # OpenWrt prepare wrapper is substituted for this local stage.
    unpack_line = re.findall(r'^PKG_UNPACK=.*$', prepare, re.M)
    assert len(unpack_line) == 1
    prep_make = t/'prepare-test.mk'
    prep_make.write_text('PKG_NAME:=luci-app-fchomo\nPKG_BUILD_DIR:=' + str(build) + '\n' +
                         unpack_line[0] + '\nall:\n\t$(PKG_UNPACK)\n')
    sh('make','-f',str(prep_make),cwd=pkg)
    js=build/'htdocs/luci-static/resources/fchomo/md5.js'
    assert js.is_file() and not js.is_symlink() and js.read_bytes()==(assets/'md5-lite.min.js').read_bytes()
    assert (js.parent/'js-md5-LICENSE.txt').read_bytes()==(assets/'LICENSE.txt').read_bytes()
    page=(build/'htdocs/luci-static/resources/fchomo.js').read_text()
    assert any(b'<article>' in gzip.decompress(base64.b64decode(v)) for v in re.findall(r"'(H4sI[A-Za-z0-9+/=]+)'",page))
    assert 'c2hhcmstdGFpa28uZ2lm' not in page
    for platform in ('immortalwrt','lede'):
        shutil.copy2(root/f'configs/x86_64-{platform}.config',t/'.config')
        sh(sys.executable,str(assets/'check.py'),'config',cwd=t)
    p=t/'.config';p.write_text(p.read_text().replace('CONFIG_PACKAGE_mihomo=y','')+'\nCONFIG_PACKAGE_luci-app-openclash=y\n')
    assert sh(sys.executable,str(assets/'check.py'),'config',cwd=t,ok=False).returncode!=0
    conflict=t/'clashoo/Makefile';conflict.write_text(conflict.read_text().replace('define Package/clashoo','define UNKNOWN'))
    assert sh('git','apply','--reverse','--check',patch,cwd=t,ok=False).returncode!=0
print('PASS: patch/apply/reverse/drift; shell syntax; provider/global paths; staged install; offline UI; both configs and negative guard')
