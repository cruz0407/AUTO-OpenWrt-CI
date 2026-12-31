#!/usr/bin/env bash
# Called from the OpenWrt source root, after feeds update/install.
set -euo pipefail
assets=$(cd "$(dirname "$0")" && pwd)
feed=$(realpath feeds/small)
for pkg in clashoo luci-app-clashoo luci-app-fchomo; do
  active=$(realpath -e "package/feeds/small/$pkg")
  [[ "$active" == "$feed/$pkg" ]] || { echo "Wrong active $pkg recipe: $active" >&2; exit 1; }
done
# Fail on unexpected upstream changes rather than silently staging unsafe aliases.
if git -C "$feed" apply --check "$assets/isolate.patch"; then
  git -C "$feed" apply "$assets/isolate.patch"
elif git -C "$feed" apply --reverse --check "$assets/isolate.patch"; then
  : # Both packages are already isolated.
else
  # small 81402cc added a Build/Prepare hook which overwrites the
  # vendored MD5 with a symlink-derived upstream minified file. Accept only
  # that known recipe, replacing its entire competing preparation path.
  [[ "$(sha256sum "$feed/luci-app-fchomo/Makefile" | cut -d ' ' -f 1)" == \
    42e08386d882052f31047646b2722d8872196ffa1ae59fe84d9fb2a6301d4360 ]] || {
      echo "Unknown Mihomo isolation recipe drift" >&2; exit 1;
    }
  # Keep every Clashoo hunk byte-for-byte and replace only the FCHomo hunk.
  # A single git apply invocation prevents partial application.
  alternate=$(
    awk '
      /^diff --git / {
        skip = ($0 == "diff --git a/luci-app-fchomo/Makefile b/luci-app-fchomo/Makefile")
        removed += skip
      }
      !skip { print }
      END { if (removed != 1) exit 1 }
    ' "$assets/isolate.patch" && cat "$assets/fchomo-prepare.patch"
  )
  printf '%s\n' "$alternate" | git -C "$feed" apply --check
  printf '%s\n' "$alternate" | git -C "$feed" apply
fi
install -m644 "$assets/md5-lite.min.js" "$assets/prepare-assets.py" "$feed/luci-app-fchomo/"
install -m644 "$assets/LICENSE.txt" "$feed/luci-app-fchomo/js-md5-LICENSE.txt"
# feeds update indexed the original provider. Force both feed and combined metadata to refresh.
rm -f feeds/small.index
./scripts/feeds update -i small
rm -f tmp/.packageinfo tmp/.config-package.in
