#!/bin/bash
# Preserve multi-word target CC/CXX through the ICU 72.1 configure wrapper.
set -euo pipefail
assets=$(cd "$(dirname "$0")" && pwd)
fail() { echo "ICU 72.1 configure fix: $1; refusing to modify the recipe" >&2; exit 1; }
feed=$(realpath -e feeds/packages) || fail "packages feed not found"
pkg=$(realpath -e package/feeds/packages/icu) || fail "active ICU recipe not found"
[[ "$pkg" = "$feed/libs/icu" ]] || {
  fail "unexpected active recipe path"
}
recipe="$pkg/Makefile"
# A different source/version must be reviewed, not patched by assumption.
[[ -f "$recipe" ]] || fail "Makefile missing"
grep -Fxq 'PKG_NAME:=icu4c' "$recipe" &&
grep -Fxq 'MAJOR_VERSION:=72' "$recipe" &&
grep -Fxq 'MINOR_VERSION:=1' "$recipe" &&
grep -Fxq 'PKG_HASH:=a2d2d38217092a7ed56635e34467f92f976b370e20182ad325edea6681a71d68' "$recipe" ||
  fail "recipe identity/version/hash mismatch"
patches="$pkg/patches"
[[ ! -L "$patches" ]] || fail "patch directory is a symlink"
dest="$patches/950-preserve-configure-arguments.patch"
if [[ -e "$dest" || -L "$dest" ]]; then
  [[ -f "$dest" && ! -L "$dest" ]] && cmp -s "$assets/950-preserve-configure-arguments.patch" "$dest" || {
    fail "unexpected existing configure patch"
  }
else
  install -Dm644 "$assets/950-preserve-configure-arguments.patch" "$dest"
fi
echo "Verified active ICU 72.1 recipe; installed scoped configure argument patch"
