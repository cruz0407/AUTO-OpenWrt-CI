"""Run the Immortal service callbacks with sandboxed binaries, UCI and procd mocks."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

DIY = Path(__file__).resolve().parents[1] / "diy_part/immortalwrt_diy"


class Service(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.t = Path(self.temp.name)
        self.custom = self.t / "custom"
        self.custom.mkdir()
        self.packaged = self.t / "packaged"
        self.packaged.write_text('#!/bin/sh\n[ "$1" = hash ] && printf "HASH"\n')
        self.packaged.chmod(0o755)
        self.db = self.t / "old.db"
        self.command = self.t / "command"
        self.log = self.t / "private.log"
        self.script = self.t / "service.sh"
        self.script.write_text((DIY / "filebrowser-init.sh").read_text()
                               .replace("/usr/bin/filebrowser", str(self.packaged))
                               .replace("/var/log/filebrowser.log", str(self.log)))

    def start(self, enabled="1", cert="", key=""):
        mock = r'''
uci() {
 case "$3" in
  *.enable) echo "$ENABLE";;
  *.executable_directory) echo "$CUSTOM";;
  *.database) echo "$DB";;
  *.root_path) echo "$CUSTOM";;
  *.username) echo old-user;;
  *.password) echo private;;
  *.ssl_cert) echo "$CERT";;
  *.ssl_key) echo "$KEY";;
 esac
}
logger() { :; }
procd_open_instance() { :; }
procd_close_instance() { :; }
procd_set_param() {
 if [ "$1" = command ]; then
  shift
  printf '%s\n' "$@" > "$COMMAND"
 fi
}
. "$SCRIPT"
start_service
'''
        return subprocess.run(["sh", "-c", mock], env={**os.environ, "ENABLE": enabled,
                              "CUSTOM": str(self.custom), "DB": str(self.db),
                              "CERT": cert, "KEY": key, "COMMAND": str(self.command),
                              "SCRIPT": str(self.script)}, capture_output=True, text=True)

    def test_disabled(self):
        self.assertEqual(self.start("0").returncode, 0)
        self.assertFalse(self.command.exists())
        self.assertFalse(self.db.exists())

    def test_existing_db_and_fallback(self):
        self.db.write_bytes(b"existing database fixture")
        (self.custom / "filebrowser").write_text("not executable")
        self.assertEqual(self.start(cert="cert with space", key="key with space").returncode, 0)
        args = self.command.read_text().splitlines()
        self.assertEqual(args[0], str(self.packaged))
        self.assertIn(str(self.db), args)
        self.assertNotIn("--username", args)
        self.assertNotIn("--password", args)
        self.assertEqual(args[args.index("--cert")+1], "cert with space")
        self.assertEqual(args[args.index("--key")+1], "key with space")
        self.assertEqual(self.db.read_bytes(), b"existing database fixture")
        self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)

    def test_custom_binary_and_new_db(self):
        custom = self.custom / "filebrowser"
        custom.write_bytes(self.packaged.read_bytes())
        custom.chmod(0o755)
        self.assertEqual(self.start().returncode, 0)
        args = self.command.read_text().splitlines()
        self.assertEqual(args[0], str(custom))
        self.assertEqual(args[args.index("--username")+1], "old-user")
        self.assertEqual(args[args.index("--password")+1], "HASH")
        self.assertFalse(self.db.exists())  # mock procd only, no real database write
        self.assertNotEqual(self.start(cert="cert").returncode, 0)

    def test_migration(self):
        log = self.t / "uci.log"
        mock = r'''
uci() {
 if [ "$1" = -q ]; then
  shift
  case "$2" in
   'filebrowser.@global[0]') [ "$HAS_GLOBAL" = yes ] && echo global && return 0; return 1;;
   filebrowser.config) echo filebrowser;;
   filebrowser.config.addr_type) echo lan;;
   network.lan.ipaddr) echo "$LAN";;
   filebrowser.config.db_dir) echo '/mnt/data';;
   filebrowser.config.db_name) echo '/legacy.db';;
   filebrowser.config.port) echo '8989';;
   filebrowser.config.root_dir) echo '/legacy/root';;
   filebrowser.config.enabled) echo '1';;
   *) return 1;;
  esac
 else
  printf '%s\n' "$*" >> "$LOG"
  [ "$1" = add ] && echo cfg01
  return 0
 fi
}
logger() { :; }
. "$MIGRATION"
'''
        def invoke(has_global, lan):
            log.write_text("")
            return subprocess.run(["sh", "-c", mock], capture_output=True, text=True,
                                  env={**os.environ, "HAS_GLOBAL": has_global, "LAN": lan,
                                       "LOG": str(log), "MIGRATION": str(DIY / "filebrowser-migrate.sh")})
        self.assertEqual(invoke("yes", "").returncode, 0)
        self.assertEqual(log.read_text(), "")
        self.assertNotEqual(invoke("no", "").returncode, 0)
        self.assertEqual(log.read_text(), "")
        self.assertEqual(invoke("no", "192.168.5.3/24").returncode, 0)
        calls = log.read_text()
        self.assertIn("set filebrowser.cfg01.address=192.168.5.3", calls)
        self.assertIn("set filebrowser.cfg01.database=/mnt/data/legacy.db", calls)
        self.assertIn("set filebrowser.cfg01.port=8989", calls)
        self.assertIn("set filebrowser.cfg01.root_path=/legacy/root", calls)
        self.assertIn("set filebrowser.cfg01.enable=1", calls)
        self.assertNotIn("delete", calls)
        self.assertNotIn("password", calls)
        self.assertIn("commit filebrowser", calls)
