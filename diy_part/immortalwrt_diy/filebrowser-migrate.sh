#!/bin/sh
# Preserve existing LuCI globals; only map the older standalone backend schema.
# Leave the original named section and database untouched.
uci -q get 'filebrowser.@global[0]' >/dev/null && exit 0
[ "$(uci -q get filebrowser.config)" = filebrowser ] || exit 0

get() { uci -q get "filebrowser.config.$1"; }
case "$(get addr_type)" in
    local) address=127.0.0.1 ;;
    lan)
        address="$(uci -q get network.lan.ipaddr)"
        address="${address%%/*}"
        # Never broaden a missing LAN bind to all interfaces.
        [ -n "$address" ] || { logger -t filebrowser "Legacy LAN address unavailable; migration deferred"; exit 1; }
        ;;
    wan) address=0.0.0.0 ;;
    *) logger -t filebrowser "Unrecognized legacy bind; migration deferred"; exit 1 ;;
esac
db_dir="$(get db_dir)"
db_name="$(get db_name | sed 's#/##g')"
[ -n "$db_dir" ] && [ -n "$db_name" ] || exit 1
section="$(uci add filebrowser global)" || exit 1
if uci set "filebrowser.$section.address=$address" &&
   uci set "filebrowser.$section.database=${db_dir%/}/$db_name" &&
   uci set "filebrowser.$section.port=$(get port)" &&
   uci set "filebrowser.$section.root_path=$(get root_dir)" &&
   uci set "filebrowser.$section.enable=$(get enabled)" &&
   uci set "filebrowser.$section.executable_directory=/tmp" &&
   uci commit filebrowser; then
    exit 0
fi
uci revert filebrowser
exit 1
