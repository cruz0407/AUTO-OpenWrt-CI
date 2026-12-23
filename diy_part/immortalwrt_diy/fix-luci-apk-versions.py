"""Normalize two known bad LuCI packaging versions, not upstream source tags."""
from pathlib import Path

# Paths are relative to the OpenWrt build root, as used by diy-part2.sh.
FIXES = (
    ("package/custom_packages/luci-lib-docker/collections/luci-lib-docker/Makefile",
     "v0.3.4", "0.3.4"),
    ("feeds/kenzo/luci-theme-design/Makefile", "5.8.0-20240106", "5.8.0.20240106"),
)


def main():
    for name, old, new in FIXES:
        recipe = Path(name)
        if not recipe.is_file():
            print(f"[apk-compat] {name}: absent, not patched")
            continue
        lines = recipe.read_bytes().splitlines(keepends=True)
        before = f"PKG_VERSION:={old}".encode()
        matches = [i for i, line in enumerate(lines) if line.rstrip(b"\r\n") == before]
        if not matches:
            # New upstream versions and unrelated declarations are not rewritten.
            print(f"[apk-compat] {name}: exact old declaration absent, not patched")
            continue
        if len(matches) != 1:
            raise SystemExit(f"[apk-compat] ambiguous PKG_VERSION in {name}")
        i = matches[0]
        lines[i] = f"PKG_VERSION:={new}".encode() + lines[i][len(before):]
        recipe.write_bytes(b"".join(lines))
        print(f"[apk-compat] {name}: {old} -> {new}")


if __name__ == "__main__":
    main()
