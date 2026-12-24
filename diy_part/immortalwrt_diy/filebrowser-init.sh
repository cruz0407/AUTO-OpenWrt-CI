#!/bin/sh /etc/rc.common

START=99
USE_PROCD=1
LOG_PATH=/var/log/filebrowser.log

config_t_get() {
    local ret
    ret="$(uci -q get "filebrowser.@global[0].$1")"
    [ -n "$ret" ] || ret="$2"
    printf '%s\n' "$ret"
}

start_service() {
    [ "$(config_t_get enable 0)" = 1 ] || return 0
    local address port database username password cert key root_path dir bin hash_pass
    address="$(config_t_get address 0.0.0.0)"
    port="$(config_t_get port 8088)"
    database="$(config_t_get database /etc/filebrowser.db)"
    username="$(config_t_get username admin)"
    password="$(config_t_get password '')"
    cert="$(config_t_get ssl_cert '')"
    key="$(config_t_get ssl_key '')"
    root_path="$(config_t_get root_path /root)"
    dir="$(config_t_get executable_directory /tmp)"
    bin="$dir/filebrowser"
    [ -x "$bin" ] || bin=/usr/bin/filebrowser
    [ -x "$bin" ] || { logger -t filebrowser "No executable found"; return 1; }

    mkdir -p "$(dirname "$database")" "$root_path" "$(dirname "$LOG_PATH")" || return 1
    # Existing database accounts are never passed to quick setup or reset.
    set -- "$bin" -a "$address" -p "$port" -r "$root_path" -d "$database" -l "$LOG_PATH"
    if [ ! -e "$database" ]; then
        set -- "$@" --username "$username"
        if [ -n "$password" ]; then
            hash_pass="$("$bin" hash "$password")" || return 1
            [ -n "$hash_pass" ] || return 1
            set -- "$@" --password "$hash_pass"
        fi
    fi
    if [ -n "$cert" ] || [ -n "$key" ]; then
        [ -n "$cert" ] && [ -n "$key" ] || { logger -t filebrowser "TLS requires certificate and key"; return 1; }
        set -- "$@" --cert "$cert" --key "$key"
    fi
    # FileBrowser may generate an initial password into its log.
    (umask 077; touch "$LOG_PATH") || return 1
    chmod 600 "$LOG_PATH" || return 1
    procd_open_instance
    procd_set_param command "$@"
    procd_set_param stderr 1
    procd_close_instance
}

service_triggers() {
    procd_add_reload_trigger filebrowser
}
