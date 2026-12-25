#!/usr/bin/env bash
# Usage: bash tests/ci_icu_ccache_smoke.sh LEDE_PACKAGES_CHECKOUT ICU72_SOURCE_TGZ
# Exercise the recipe's complete patch stack with native GCC and real ccache.
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
feed=$(realpath -e "${1:?packages checkout required}")
archive=$(realpath -e "${2:?source archive required}")
printf '%s  %s\n' a2d2d38217092a7ed56635e34467f92f976b370e20182ad325edea6681a71d68 "$archive" | sha256sum -c -
command -v ccache >/dev/null
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export CCACHE_DIR="$work/cache"
cd "$work"
mkdir -p feeds/packages/libs package/feeds/packages
cp -r "$feed/libs/icu" feeds/packages/libs/
ln -s ../../../feeds/packages/libs/icu package/feeds/packages/icu
setup="$repo/diy_part/lede_diy/icu/setup.sh"
recipe=feeds/packages/libs/icu/Makefile
cp "$recipe" recipe.original
sed -i 's/^MAJOR_VERSION:=72$/MAJOR_VERSION:=73/' "$recipe"
if bash "$setup" > drift.log 2>&1; then exit 1; fi
grep -F 'recipe identity/version/hash mismatch' drift.log
test ! -e feeds/packages/libs/icu/patches/950-preserve-configure-arguments.patch
cp recipe.original "$recipe"
for pass in 1 2; do bash "$setup"; done
cmp recipe.original "$recipe"
tar -xzf "$archive" icu/source
scope=950-preserve-configure-arguments.patch
for p in feeds/packages/libs/icu/patches/*.patch; do
  [[ ${p##*/} == "$scope" ]] || patch -d icu/source -p1 --batch < "$p"
done
triplet=$(gcc -dumpmachine)
args=(--target="$triplet" --host="$triplet" --build="$triplet" --disable-tests --disable-samples)
for mode in original cached plain; do
  mkdir "$mode"
  if [[ $mode == cached ]]; then
    patch -d icu/source -p1 --batch --fuzz=0 < "feeds/packages/libs/icu/patches/$scope"
  fi
  (
    cd "$mode"
    prefix='ccache '
    [[ $mode != plain ]] || prefix=''
    cmd=(../icu/source/runConfigureICU Linux/gcc "CC=${prefix}gcc" "CXX=${prefix}g++" "${args[@]}")
    if [[ $mode == original ]]; then
      if "${cmd[@]}" > configure.out 2>&1; then exit 1; fi
      grep -F 'C compiler cannot create executables' configure.out
    else
      "${cmd[@]}" > configure.out 2>&1 || { tail -20 configure.out; exit 1; }
      grep -Fx "CC = ${prefix}gcc" icudefs.mk
      grep -Fx "CXX = ${prefix}g++" icudefs.mk
    fi
  )
done
