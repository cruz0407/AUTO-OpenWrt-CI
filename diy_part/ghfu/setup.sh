#!/bin/bash
# Only modify the active downstream GHFU recipe, never its upstream repository.
set -euo pipefail
assets=$(cd "$(dirname "$0")" && pwd)
platform=${1:-}
case "$platform" in lede|immortalwrt) ;; *) exit 1 ;; esac
feed=$(realpath -e feeds/ghfu)
pkg=$(realpath -e package/feeds/ghfu/luci-app-ghfu)
[[ "$pkg" = "$feed/luci-app-ghfu" ]] || { echo "wrong active GHFU recipe" >&2; exit 1; }
if git -C "$feed" apply --check "$assets/ghfu.patch"; then
    git -C "$feed" apply "$assets/ghfu.patch"
else
    git -C "$feed" apply --reverse --check "$assets/ghfu.patch" || exit 1
fi
install -Dm644 "$assets/policy.lua" "$pkg/luasrc/model/ghfu_policy.lua"
mkdir -p "$pkg/root/usr/share/ghfu"
printf '%s\n' "$platform" > "$pkg/root/usr/share/ghfu/platform"
chmod 644 "$pkg/root/usr/share/ghfu/platform"
rm -f tmp/.packageinfo tmp/.config-package.in
