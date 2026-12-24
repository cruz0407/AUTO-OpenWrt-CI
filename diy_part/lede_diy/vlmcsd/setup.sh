#!/bin/bash
# Fix the active Lienol recipe's unquoted multi-word CC display macro only.
set -euo pipefail
assets=$(cd "$(dirname "$0")" && pwd)
feed=$(realpath -e feeds/lienol)
pkg=$(realpath -e package/feeds/lienol/vlmcsd)
[[ "$pkg" = "$feed/other/lean/vlmcsd" ]] || {
  echo "unexpected active vlmcsd recipe" >&2
  exit 1
}
recipe="$pkg/Makefile"
grep -Fxq 'PKG_NAME:=vlmcsd' "$recipe"
grep -Fxq 'PKG_REAL_VERSION:=svn1113' "$recipe"
grep -Fxq 'PKG_HASH:=62f55c48f5de1249c2348ab6b96dabbe7e38899230954b0c8774efb01d9c42cc' "$recipe"
patches="$pkg/patches"
[[ ! -L "$patches" ]]
dest="$patches/950-ccache-compiler-name.patch"
if [[ -e "$dest" || -L "$dest" ]]; then
  [[ -f "$dest" && ! -L "$dest" ]] && cmp -s "$assets/950-ccache-compiler-name.patch" "$dest" || {
    echo "unexpected existing vlmcsd compiler patch" >&2
    exit 1
  }
else
  install -Dm644 "$assets/950-ccache-compiler-name.patch" "$dest"
fi
echo "Verified active vlmcsd svn1113 recipe; installed scoped ccache compiler-name patch"
