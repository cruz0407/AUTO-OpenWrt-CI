#!/usr/bin/env python3
"""Patch active pinned iFit Lua templates only; preserve all theme assets."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
TEMPLATES = ("header.htm", "header_login.htm", "footer.htm")
ANCHOR = b'\tlocal disp = require "luci.dispatcher"\n'
MARKER = b'-- iFit\'s legacy Lua menu renderer expects'
ADAPTER = (ROOT / "adapter.lua").read_bytes()


def patch(root=Path(".")):
    recipe = root / "package/feeds/kenzo/luci-theme-ifit"
    expected = root / "feeds/kenzo/luci-theme-ifit"
    if not recipe.exists() and not expected.exists():
        print("iFit recipe absent; no theme adaptation needed")
        return
    if recipe.resolve(strict=True) != expected.resolve(strict=True):
        raise ValueError("unexpected active iFit recipe")
    makefile = (recipe / "Makefile").read_bytes()
    if not re.search(rb'^PKG_VERSION:=2\.0\.0$', makefile, re.M):
        raise ValueError("unexpected iFit version; review compatibility before patching")
    updates = []
    for name in TEMPLATES:
        path = recipe / "files/templates" / name
        old = path.read_bytes()
        if old.count(ANCHOR) != 1:
            raise ValueError("unexpected iFit dispatcher anchor: " + name)
        replacement = ANCHOR + ADAPTER
        if replacement in old and old.count(MARKER) == 1:
            continue
        if MARKER in old:
            raise ValueError("unexpected partially adapted iFit template: " + name)
        updates.append((path, old.replace(ANCHOR, replacement)))
    # Do not install a global login-header override. The iFit login selects
    # its own header locally, with its original per-request include guard.
    path = recipe / "files/templates/sysauth.htm"
    old = path.read_bytes()
    pairs = (
        (b"<%+header_login%>", b'<% if not luci.dispatcher.context.template_header_sent then include("themes/ifit/header_login"); luci.dispatcher.context.template_header_sent = true end %>'),
        (b'<form action="<%=pcdata(luci.http.getenv("REQUEST_URI"))%>">', b'<form method="post" action="<%=pcdata(luci.http.getenv("REQUEST_URI"))%>">'),
    )
    new = old
    for before, after in pairs:
        if new.count(before) == 1 and after not in new:
            new = new.replace(before, after)
        elif new.count(after) != 1 or before in new:
            raise ValueError("unexpected iFit login form or header template")
    updates.append((path, new))
    path = recipe / "files/10_luci-theme-ifit"
    old = path.read_bytes()
    move = b'[ -f /usr/lib/lua/luci/view/themes/ifit/out_header_login.htm ] && mv -f /usr/lib/lua/luci/view/themes/ifit/out_header_login.htm /usr/lib/lua/luci/view/header_login.htm\n'
    if old.count(move) == 1:
        updates.append((path, old.replace(move, b"")))
    elif b"/usr/lib/lua/luci/view/header_login.htm" in old:
        raise ValueError("unexpected global iFit login header override")
    for path, data in updates:
        if path.read_bytes() != data:
            path.write_bytes(data)
    print("iFit request-local dispatcher adapter verified")


if __name__ == "__main__":
    patch()
