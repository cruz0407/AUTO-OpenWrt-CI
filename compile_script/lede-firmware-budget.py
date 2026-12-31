#!/usr/bin/env python3
"""Keep a trusted LEDE x86 build below the hosted runner's hard deadline.

Do not turn a timeout into success or retry it serially. Only mark a compiler
checkpoint eligible after the whole owned process tree has stopped.
"""
import ctypes
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


TERM_GRACE = 10
KILL_GRACE = 10
POLL = 0.05
TIMEOUT = 124


class Cancelled(Exception):
    pass


def cancel(signum, frame):
    raise Cancelled()


def adopted_children():
    # Linux runner only. After a make worker exits, detached grandchildren
    # are reparented here rather than escaping to init.
    # Some Linux-compatible runners do not expose task/children. Fall back
    # to the PPid field in procfs; the authoritative waitid check below still
    # refuses a checkpoint if this inventory misses any living child.
    parent = os.getpid()
    try:
        return [int(pid) for pid in Path(f"/proc/self/task/{parent}/children").read_text().split()]
    except FileNotFoundError:
        result = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                fields = (entry / "stat").read_bytes().rsplit(b")", 1)[1].split()
            except (FileNotFoundError, ProcessLookupError, PermissionError, IndexError):
                continue
            if len(fields) > 1 and int(fields[1]) == parent:
                result.append(int(entry.name))
        return result


def signal_processes(proc, sig):
    # Once the leader has been reaped its PID may eventually be reused.
    # Kill its process group only while the still-owned leader is unreaped;
    # after that, adopted children are individually tracked instead.
    if proc.returncode is None:
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass
    for pid in adopted_children():
        if pid == proc.pid:
            continue
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass


def reap(proc):
    proc.poll()  # let Popen reap its own leader
    for pid in adopted_children():
        if pid == proc.pid:
            continue
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
    if proc.returncode is None:
        return False
    # A missing procfs entry must not be confused with "no children".
    # WNOWAIT preserves any child exit for the next reap pass.
    try:
        os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return True
    return False


def drain(proc):
    # Kill only our new process group and descendants adopted by this
    # subreaper. Repeatedly signal adopted descendants, including those
    # that created another session/process group. No unrelated job process.
    for sig, grace in ((signal.SIGTERM, TERM_GRACE), (signal.SIGKILL, KILL_GRACE)):
        limit = time.monotonic() + grace
        while time.monotonic() < limit:
            if reap(proc):
                return True
            signal_processes(proc, sig)
            time.sleep(POLL)
    return reap(proc)


def run_until(argv, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return TIMEOUT, True, False
    proc = subprocess.Popen(argv, start_new_session=True)
    try:
        code = proc.wait(timeout=remaining)
    except subprocess.TimeoutExpired:
        return TIMEOUT, drain(proc), True
    except BaseException:
        drain(proc)
        raise
    if not reap(proc):
        # An unexpected surviving writer invalidates even a nominal build.
        drain(proc)
        print("LEDE build left a background process; refusing checkpoint/publication", flush=True)
        return 1, False, False
    return code, True, False


def write_checkpoint():
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="ascii") as stream:
            stream.write("checkpoint_safe=true\n")


def main(absolute_deadline, jobs):
    # No time can be recovered by using a new budget on a retry.
    deadline = time.monotonic() + (absolute_deadline - time.time())
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:
        raise OSError("cannot establish LEDE build subreaper")
    signal.signal(signal.SIGTERM, cancel)
    signal.signal(signal.SIGINT, cancel)
    try:
        code, stopped, expired = run_until(["make", "CCACHE_COMPILERCHECK=content", f"-j{jobs}"], deadline)
        parallel_expired = expired
        if stopped and code != 0 and not expired and deadline > time.monotonic():
            print("::warning::Parallel firmware build failed; retrying with one thread and verbose output (original failure above).", flush=True)
            code, stopped, expired = run_until(["make", "CCACHE_COMPILERCHECK=content", "-j1", "V=s"], deadline)
        if expired or (code == TIMEOUT and deadline <= time.monotonic()):
            print("::error::LEDE stopped at the build deadline; no firmware will be published", flush=True)
            if stopped and parallel_expired:
                write_checkpoint()
        return code if code >= 0 else 1
    except Cancelled:
        # An external cancellation must never offer a checkpoint.
        return 1


if __name__ == "__main__":
    if len(sys.argv) != 3 or not sys.argv[1].isdigit() or not sys.argv[2].isdigit() or int(sys.argv[2]) < 1:
        raise SystemExit("invalid LEDE build deadline or thread count")
    sys.exit(main(int(sys.argv[1]), int(sys.argv[2])))
