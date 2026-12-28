#!/usr/bin/env python3
"""Adjust only the config_generate fallback for the static LAN interface."""
from pathlib import Path
import re


PATTERN = re.compile(rb'^[ \t]*lan\) ipad=\$\{ipaddr:-"(192\.168\.1\.1|192\.168\.5\.3)"\} ;;[ \t]*$', re.M)
CONFIG = Path("package/base-files/files/bin/config_generate")


def set_lan_default(path=CONFIG):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing or linked upstream config_generate")
    original = path.read_bytes()
    matches = list(PATTERN.finditer(original))
    if len(matches) != 1 or len(re.findall(rb"^[ \t]*lan\) ipad=", original, re.M)) != 1:
        raise ValueError("expected exactly one known static LAN fallback in config_generate")
    match = matches[0]
    if match[1] == b"192.168.1.1":
        path.write_bytes(original[:match.start(1)] + b"192.168.5.3" + original[match.end(1):])
    print("R66S static LAN default: 192.168.5.3")


if __name__ == "__main__":
    set_lan_default()
