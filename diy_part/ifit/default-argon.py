#!/usr/bin/env python3
"""Set the factory LuCI config to Argon; theme registration never overrides an existing choice."""
from pathlib import Path
import re

BASE = "feeds/luci/modules/luci-base/root/etc/config/luci"
THEMES = {
    "argon": "root/etc/uci-defaults/30_luci-theme-argon",
    "design": "root/etc/uci-defaults/30_luci-theme-design",
    "glass": "root/etc/uci-defaults/30_luci-theme-glass",
    "ifit": "files/10_luci-theme-ifit",
}
LINES = {
    "argon": b"\t\tset luci.main.mediaurlbase=/luci-static/argon\n",
    "design": b"\t\tset luci.main.mediaurlbase=/luci-static/design\n",
    "glass": b'[ "$PKG_UPGRADE" = 1 ] || uci -q set luci.main.mediaurlbase=/luci-static/glass\n',
    "ifit": b"\tset luci.main.mediaurlbase=/luci-static/ifit\n",
}
BASE_RE = re.compile(rb'^[\t ]*option mediaurlbase /luci-static/(bootstrap|argon)[\t ]*$', re.M)


def patch(root=Path(".")):
    base = root / BASE
    raw = base.read_bytes()
    matches = list(BASE_RE.finditer(raw))
    if len(matches) != 1:
        raise ValueError("unexpected LuCI factory mediaurlbase")
    m = matches[0]
    updates = [(base, raw[:m.start(1)] + b"argon" + raw[m.end(1):])]
    # Theme install scripts register names; factory config owns the default.
    # Existing user config restored by sysupgrade is never rewritten here.
    for name, rel in THEMES.items():
        theme = root / "feeds/kenzo" / ("luci-theme-" + name)
        path = theme / rel
        active = root / "package/feeds/kenzo" / ("luci-theme-" + name)
        if not active.exists() or active.resolve() != theme.resolve():
            raise ValueError("unexpected active theme recipe: " + name)
        old = path.read_bytes()
        line = LINES[name]
        if old.count(line) == 1:
            new = old.replace(line, b"")
        elif b"luci.main.mediaurlbase" not in old:
            new = old
        else:
            raise ValueError("unexpected theme default writer: " + name)
        if b"luci.main.mediaurlbase" in new:
            raise ValueError("multiple theme default writers: " + name)
        updates.append((path, new))
    for path, new in updates:
        if path.read_bytes() != new:
            path.write_bytes(new)
    print("Argon factory theme default verified; existing theme choice preserved")


if __name__ == "__main__":
    patch()
