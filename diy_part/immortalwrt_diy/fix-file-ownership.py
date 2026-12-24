"""APK-specific, explicit ownership for the FileBrowser/ZeroTier service files."""
from pathlib import Path
import os
import subprocess
import sys

HERE = Path(__file__).resolve().parent
KENZO = Path("feeds/kenzo")
FB = KENZO / "filebrowser"
UI = KENZO / "luci-app-filebrowser"
NATIVE_ZT = Path("feeds/luci/applications/luci-app-zerotier")
BACKEND_ZT = Path("feeds/packages/net/zerotier")
LEGACY_ZT = Path("feeds/lienol/other/lean/luci-app-zerotier")


def change(path, old, new):
    data = path.read_text()
    if new and data.count(new) == 1:
        return
    if data.count(old) == 1:
        path.write_text(data.replace(old, new))
    else:
        raise ValueError(f"Unexpected upstream content in {path}")


def links(name):
    return sorted(Path("package/feeds").glob(f"*/{name}"))


def assert_active(name, source):
    active = links(name)
    if len(active) != 1 or active[0].resolve(strict=True) != source.resolve(strict=True):
        raise ValueError(f"{name}: unexpected active source(s): {active}; expected {source}")


def select_native_zerotier():
    for link in links("luci-app-zerotier"):
        source = link.resolve(strict=True)
        if source == LEGACY_ZT.resolve():
            if not link.is_symlink():
                raise ValueError(f"Not a feed link: {link}")
            link.unlink()
        elif source != NATIVE_ZT.resolve(strict=True):
            raise ValueError(f"Unexpected ZeroTier LuCI source: {source}")
    if not links("luci-app-zerotier"):
        # All feeds/dependencies have already been installed. The official
        # LuCI recipe depends on the same zerotier backend; avoid a second
        # feeds install scan of stale generated links/metadata.
        link = Path("package/feeds/luci/luci-app-zerotier")
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(os.path.relpath(NATIVE_ZT.resolve(strict=True), link.parent.resolve()))
    assert_active("luci-app-zerotier", NATIVE_ZT)
    assert_active("zerotier", BACKEND_ZT)
    # Never use the old Lienol scripts with the modern backend's global/network schema.
    if (NATIVE_ZT / "root/etc/init.d/zerotier").exists():
        raise ValueError("Native ZeroTier LuCI unexpectedly installs the backend init script")


def prepare_filebrowser():
    assert_active("filebrowser", FB)
    assert_active("luci-app-filebrowser", UI)
    # The legacy GUI uses 'global' whereas the standalone Kenzo backend uses
    # the named 'config' section. Keep the GUI-matched pair and only strip the
    # backend duplicate destinations, preserving the packaged /usr/bin binary.
    change(FB / "Makefile",
           "\t$(call GoPackage/Package/Install/Bin,$(1))\n\n"
           "\t$(INSTALL_DIR) $(1)/etc/config\n"
           "\t$(INSTALL_CONF) $(CURDIR)/files/filebrowser.config $(1)/etc/config/filebrowser\n"
           "\t$(INSTALL_DIR) $(1)/etc/init.d\n"
           "\t$(INSTALL_BIN) $(CURDIR)/files/filebrowser.init $(1)/etc/init.d/filebrowser",
           "\t$(call GoPackage/Package/Install/Bin,$(1))\n\t# config and service belong to luci-app-filebrowser")
    # Init script must track the package version rather than be carried as a
    # user conffile; the actual UCI configuration remains protected.
    change(UI / "Makefile",
           "/etc/config/filebrowser\n/etc/init.d/filebrowser\nendef",
           "/etc/config/filebrowser\nendef")
    for recipe in (FB / "Makefile", UI / "Makefile"):
        change(recipe, "PKG_RELEASE:=1\n", "PKG_RELEASE:=2\n")
    config = UI / "root/etc/config/filebrowser"
    change(config, "option password 'admin'\n", "option password ''\n")
    config.chmod(0o600)
    init = UI / "root/etc/init.d/filebrowser"
    old = init.read_text()
    if "config_t_get global executable_directory /tmp" not in old and old != (HERE / "filebrowser-init.sh").read_text():
        raise ValueError(f"Unexpected FileBrowser init schema: {init}")
    init.write_bytes((HERE / "filebrowser-init.sh").read_bytes())
    init.chmod(0o755)
    migrate = UI / "root/etc/uci-defaults/90-filebrowser-legacy-config"
    migrate.write_bytes((HERE / "filebrowser-migrate.sh").read_bytes())
    migrate.chmod(0o755)
    controller = UI / "luasrc/controller/filebrowser.lua"
    change(controller, 'local fb_bin = exec_dir .. "/filebrowser"\n',
           'local fb_bin = exec_dir .. "/filebrowser"\n\tif not fs.access(fb_bin, "x") then fb_bin = "/usr/bin/filebrowser" end\n')
    rpc = UI / "root/usr/share/rpcd/ucode/luci.filebrowser"
    change(rpc, "return access(fb_bin) ? fb_bin : null;",
           "return access(fb_bin, 'x') ? fb_bin : (access('/usr/bin/filebrowser', 'x') ? '/usr/bin/filebrowser' : null);")
    settings = UI / "luasrc/model/cbi/filebrowser/settings.lua"
    change(settings, 'o = s:option(Value, "password", translate("Initial password"))\no.default = "admin"\no.rmempty = false',
           'o = s:option(Value, "password", translate("Initial password"), translate("Leave blank for a generated initial password; existing database users are unchanged."))\no.password = true\no.rmempty = true')
    change(settings, 'translate("Make sure you have enough space.<br /><font style=\'color:red\'>Be sure to fill out the executable storage directory the first time you run it, and then save the application. Then manually download, otherwise can not use!</font>")',
           'translate("Optional custom binary download. The firmware includes /usr/bin/filebrowser and uses it if no custom binary is present.")')
    # Do not allow the optional downloader to replace the APK-owned binary.
    api = UI / "luasrc/model/cbi/filebrowser/api.lua"
    change(api, 'local client_path = executable_directory .. "/filebrowser"\n\tlocal client_path_bak',
           'local client_path = executable_directory .. "/filebrowser"\n'
           '\tif fs.realpath(executable_directory) == "/usr/bin" or fs.realpath(client_path) == "/usr/bin/filebrowser" then\n'
           '\t\treturn {code = 1, error = i18n.translate("Choose a separate directory for custom binaries; update the packaged binary with the firmware.")}\n\tend\n\tlocal client_path_bak')


def verify(metadata=False):
    for name, source in (("filebrowser", FB), ("luci-app-filebrowser", UI),
                         ("zerotier", BACKEND_ZT), ("luci-app-zerotier", NATIVE_ZT)):
        assert_active(name, source)
    for path in ("etc/config/filebrowser", "etc/init.d/filebrowser"):
        if path in (FB / "Makefile").read_text() or not (UI / "root" / path).is_file():
            raise ValueError(f"FileBrowser ownership conflict: {path}")
    if (NATIVE_ZT / "root/etc/init.d/zerotier").exists() or not (BACKEND_ZT / "files/etc/init.d/zerotier").is_file():
        raise ValueError("ZeroTier init ownership conflict")
    if metadata:
        # Reuse the CI build's actual metadata parser, not just an installed link.
        snippet = r'''parse_package_metadata("tmp/.packageinfo") or die;
for my $n (@ARGV) {
  my $p = $package{$n} or die "missing $n";
  print "$n\t$p->{src}{makefile}\n";
}'''
        expected = {"filebrowser": FB, "luci-app-filebrowser": UI,
                    "zerotier": BACKEND_ZT, "luci-app-zerotier": NATIVE_ZT}
        result = subprocess.run(["perl", "-I./scripts", "-Mmetadata", "-e", snippet, *expected],
                                capture_output=True, text=True, check=True)
        config = Path(".config").read_text().splitlines()
        for line in result.stdout.splitlines():
            name, path = line.split("\t")
            if Path(path).resolve(strict=True) != (expected[name] / "Makefile").resolve(strict=True):
                raise ValueError(f"{name}: wrong active metadata source {path}")
            if f"CONFIG_PACKAGE_{name}=y" not in config:
                raise ValueError(f"{name}: not selected in effective config")
        if len(result.stdout.splitlines()) != len(expected):
            raise ValueError("Incomplete native metadata check")
        for name in ("luci-i18n-filebrowser-zh-cn", "luci-i18n-zerotier-zh-cn"):
            if f"CONFIG_PACKAGE_{name}=y" not in config:
                raise ValueError(f"{name}: missing Chinese language package")
        print("APK ownership metadata: FileBrowser and ZeroTier retained with unique compatible service owners")
    else:
        print("APK ownership: FileBrowser GUI owns config/init; ZeroTier backend owns init")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["verify"]:
            verify(metadata=True)
        elif not sys.argv[1:]:
            prepare_filebrowser()
            select_native_zerotier()
            verify()
            # Force native combined metadata regeneration after recipe/link changes.
            for name in ("tmp/.packageinfo", "tmp/.config-package.in"):
                Path(name).unlink(missing_ok=True)
            # Source links changed, not just the Makefile content; discard
            # generated package scan lists so old removed links are not prereqs.
            for pattern in (".files-packageinfo*", ".overrides-packageinfo-*"):
                for path in Path("tmp/info").glob(pattern):
                    path.unlink()
        else:
            raise ValueError("usage: fix-file-ownership.py [verify]")
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"APK ownership preflight failed: {exc}")
