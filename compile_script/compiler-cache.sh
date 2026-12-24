#!/usr/bin/env bash
# Invoked from the OpenWrt source root.
set -euo pipefail

case "${1:-}" in
  enable)
    test -f .config
    # Both upstream Kconfigs gate CCACHE on DEVEL. Expose just CCACHE in
    # this disposable CI source checkout; enabling all DEVEL options would
    # make unrelated settings visible. Fail closed if upstream drifts.
    python3 - <<'PYCONFIG'
from pathlib import Path
p = Path("config/Config-devel.in")
text = p.read_text()
old = '\tconfig CCACHE\n\t\tbool "Use ccache" if DEVEL\n'
new = '\tconfig CCACHE\n\t\tbool "Use ccache"\n'
if text.count(old) == 1 and text.count(new) == 0:
    p.write_text(text.replace(old, new))
elif text.count(old) != 0 or text.count(new) != 1:
    raise SystemExit("Unexpected upstream config CCACHE Kconfig definition")
PYCONFIG
    sed -i -E '/^(# )?CONFIG_(CCACHE|CCACHE_DIR)(=| is not set$)/d' .config
    printf '\nCONFIG_CCACHE=y\nCONFIG_CCACHE_DIR=""\n' >> .config
    ;;
  init|stats)
    [[ "$(grep -xc CONFIG_CCACHE=y .config)" = 1 ]]
    [[ "$(grep -xc 'CONFIG_CCACHE_DIR=""' .config)" = 1 ]]
    export CCACHE_DIR="$PWD/.ccache"
    export CCACHE_COMPILERCHECK=content
    # Cap disk/storage use; never import a remote origin from configuration.
    # Upstream make exports CCACHE_DIR itself; commands must force
    # CCACHE_COMPILERCHECK=content on make's command line for LEDE.
    export CCACHE_MAXSIZE="${CI_CCACHE_MAXSIZE:-2G}"
    export CCACHE_CONFIGPATH=/dev/null
    mkdir -p "$CCACHE_DIR"
    [[ ! -L "$CCACHE_DIR" ]]
    executable=ccache
    if [[ -x staging_dir/host/bin/ccache ]]; then
      executable="$PWD/staging_dir/host/bin/ccache"
    fi
    if [[ "$1" = init ]]; then
      "$executable" --version
      "$executable" --zero-stats
      if [[ -n "${GITHUB_ENV:-}" ]]; then
        printf '%s\n' "CCACHE_MAXSIZE=$CCACHE_MAXSIZE" 'CCACHE_CONFIGPATH=/dev/null' >> "$GITHUB_ENV"
      fi
    else
      "$executable" --show-stats
      du -sh -- "$CCACHE_DIR"
    fi
    ;;
  *)
    echo "Usage: $0 enable|init|stats (from OpenWrt root)" >&2
    exit 2
    ;;
esac
