#!/usr/bin/env bash
# Called from the OpenWrt source root, after feeds update/install.
set -euo pipefail
assets=$(cd "$(dirname "$0")" && pwd)
feed=$(realpath feeds/small)
for pkg in clashoo luci-app-clashoo luci-app-fchomo; do
  active=$(realpath -e "package/feeds/small/$pkg")
  [[ "$active" == "$feed/$pkg" ]] || { echo "Wrong active $pkg recipe: $active" >&2; exit 1; }
done
# Fail on unexpected drift rather than silently staging unsafe aliases.
python3 "$assets/isolate.py" "$feed"
install -m644 "$assets/md5-lite.min.js" "$assets/prepare-assets.py" "$feed/luci-app-fchomo/"
install -m644 "$assets/LICENSE.txt" "$feed/luci-app-fchomo/js-md5-LICENSE.txt"
# feeds update indexed the original provider. Force both feed and combined metadata to refresh.
rm -f feeds/small.index
./scripts/feeds update -i small
rm -f tmp/.packageinfo tmp/.config-package.in
