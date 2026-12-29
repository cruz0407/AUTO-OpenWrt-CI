#!/usr/bin/env python3
"""Bound network-only APT work on the disposable Ubuntu x86 Actions runner.

Keep normal APT authentication and all upgrade/dependency decisions.  A slow
Azure mirror can keep delivering bytes below the inactivity timeout forever;
only a confirmed timeout while acquiring from that mirror permits one switch.
"""
import argparse
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

MIRROR = Path("/etc/apt/apt-mirrors.txt")
AZURE = b"http://azure.archive.ubuntu.com/ubuntu/\tpriority:1\n"
HTTPS = (b"https://archive.ubuntu.com/ubuntu/\tpriority:2\n"
         b"https://security.ubuntu.com/ubuntu/\tpriority:3\n")
AZURE_GET = re.compile(r"^Get:\d+ http://azure\.archive\.ubuntu\.com/ubuntu(?:/| )")
PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]*")
UPDATE = ("--error-on=any", "update")
UPDATE_SECONDS = 300
DOWNLOAD_SECONDS = 900
TIMEOUT = 124
SUDO = ("sudo", "-E")
APT = ("apt-get", "-o", "Acquire::Retries=1", "-o", "Acquire::http::Timeout=15",
       "-o", "Acquire::https::Timeout=15")


class GuardError(RuntimeError):
    pass


def switch_mirror(path=MIRROR):
    """Remove only the exact priority-1 Azure line in the approved runner list."""
    path = Path(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.geteuid() or info.st_mode & 0o022
                or f.read(len(AZURE + HTTPS) + 1) != AZURE + HTTPS):
            raise GuardError("unknown runner mirror list; refusing to change it")
    fd, temporary = tempfile.mkstemp(prefix=".apt-mirrors-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), stat.S_IMODE(info.st_mode))
            os.fchown(f.fileno(), info.st_uid, info.st_gid)
            f.write(HTTPS)
            f.flush()
            os.fsync(f.fileno())
        current = path.lstat()
        if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
            raise GuardError("runner mirror list changed during review")
        os.replace(temporary, path)
        print("APT acquisition timed out on Azure; retained official HTTPS archive and security mirrors", flush=True)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def dependencies(path):
    names = Path(path).read_text(encoding="ascii").split()
    if not names or any(not PACKAGE.fullmatch(n) for n in names):
        raise GuardError("invalid compiler dependency list")
    return names


def run_acquire(args, seconds):
    command = [*SUDO, "timeout", "--kill-after=15s", str(seconds),
               *APT, *args]
    print(f"APT network-only phase: {' '.join(args[:2])}, budget {seconds}s", flush=True)
    env = dict(os.environ, LC_ALL="C")
    seen_azure = False
    with subprocess.Popen(command, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace",
                          env=env) as proc:
        for line in proc.stdout:
            seen_azure |= bool(AZURE_GET.match(line))
            print(line, end="", flush=True)
        return proc.wait(), seen_azure


def run_install(args):
    # No timeout on dpkg transactions; no ignore-missing or fix-missing.
    print(f"APT local installation phase: {' '.join(args[:2])}", flush=True)
    subprocess.run([*SUDO, *APT, *args], check=True)


def switch_runner():
    subprocess.run([*SUDO, "/usr/bin/python3", "-I", str(Path(__file__).resolve()),
                    "--switch-mirror"], check=True)


def provision(names, acquire=run_acquire, install=run_install, switch=switch_runner):
    switched = False

    def checked(args, seconds, allow_switch=True):
        nonlocal switched
        rc, azure = acquire(args, seconds)
        if rc == 0:
            return
        # GNU timeout 124 is explicit expiry. 137 may be OOM/termination;
        # signature, dependency, lock and other failures never trigger retry.
        if rc != TIMEOUT or not azure or switched or not allow_switch:
            raise GuardError(f"APT acquisition failed (exit {rc}); no retry")
        switch()
        switched = True
        # A fresh, authenticated index on the same Ubuntu pockets before retry.
        if args != UPDATE:
            checked(UPDATE, UPDATE_SECONDS, allow_switch=False)
        rc, _ = acquire(args, seconds)
        if rc != 0:
            raise GuardError(f"APT HTTPS fallback failed (exit {rc}); no retry")

    checked(UPDATE, UPDATE_SECONDS)
    for operation in (("full-upgrade",), ("install", *names)):
        checked(("--download-only", "-y", *operation), DOWNLOAD_SECONDS)
        install(("--no-download", "-y", *operation))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dependency_file", nargs="?")
    parser.add_argument("--switch-mirror", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.switch_mirror and not args.dependency_file and os.geteuid() == 0:
            switch_mirror()
        elif args.dependency_file and not args.switch_mirror:
            provision(dependencies(args.dependency_file))
        else:
            parser.error("expected a compiler dependency file")
    except (GuardError, OSError, UnicodeError, subprocess.CalledProcessError) as e:
        print(f"APT preparation failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
