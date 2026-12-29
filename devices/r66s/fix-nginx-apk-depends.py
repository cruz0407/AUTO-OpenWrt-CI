#!/usr/bin/env python3
"""Preserve nginx's two-sided version constraints in LEDE APK packaging."""
import hashlib
from pathlib import Path
import subprocess
import sys


# Pinned nginx 1.21.3-1 recipe, identical at packages b34493f and 5329ac8.
# Refuse to rewrite a different upstream recipe without rechecking it.
ORIGINAL_SHA256 = "8c52af7b0a2cc834267cec53d22130c8f9c9afd394ca9f2048941ed256c4a6d7"
RECIPE = Path("feeds/packages/net/nginx/Makefile")
# Reuse the previously tested APK ownership repair. The workflow invokes this
# entrypoint only for R66S LEDE, before defconfig and the source fingerprint.
OWNERSHIP_REPAIR = Path(__file__).resolve().parents[2] / "diy_part/immortalwrt_diy/fix-file-ownership.py"
UTILS = (
    b"nginx-ssl-util$(if $(CONFIG_NGINX_PCRE),,-nopcre)",
    b"nginx-ssl-util",
)


def declarations(name):
    legacy = name + b" (>=1.5-1) (<2)"
    apk = name + b" (>=1.5-1)$(comma) " + name + b" (<2)"
    old = b"  EXTRA_DEPENDS:=" + legacy + b"\n"
    new = b"  EXTRA_DEPENDS:=$(if $(filter y,$(CONFIG_USE_APK))," + apk + b"," + legacy + b")\n"
    return old, new


def fixed_recipe(data):
    digest = hashlib.sha256(data).hexdigest()
    if digest == PATCHED_SHA256:
        return data
    if digest != ORIGINAL_SHA256:
        raise ValueError("unexpected nginx recipe; inspect upstream APK dependency syntax before proceeding")
    for name in UTILS:
        old, new = declarations(name)
        if data.count(old) != 1:
            raise ValueError("unexpected or ambiguous nginx dependency declaration")
        data = data.replace(old, new)
    if hashlib.sha256(data).hexdigest() != PATCHED_SHA256:
        raise ValueError("unexpected nginx dependency patch output")
    return data


PATCHED_SHA256 = "e4393503da8dd63b11099e5636d6d1d02f27742c5fe3e626b1ad7bbdf77c147b"


def main():
    if RECIPE.is_symlink() or not RECIPE.is_file():
        raise SystemExit("nginx APK dependency repair: expected feed recipe not found")
    old = RECIPE.read_bytes()
    try:
        new = fixed_recipe(old)
    except ValueError as error:
        raise SystemExit("nginx APK dependency repair: " + str(error)) from None
    if new != old:
        RECIPE.write_bytes(new)
        print("nginx APK dependency repair: preserve both version bounds")
    else:
        print("nginx APK dependency repair: already fixed")
    # R66S LEDE uses the same Kenzo/official backend source arrangement as
    # ImmortalWrt. Apply the shared, guarded ownership/service repair before
    # native package metadata is generated, without altering the x86 builds.
    subprocess.run([sys.executable, str(OWNERSHIP_REPAIR)], check=True)


if __name__ == "__main__":
    main()
