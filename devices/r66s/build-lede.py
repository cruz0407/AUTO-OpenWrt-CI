#!/usr/bin/env python3
"""Run the normal parallel build once; retain just nginx/ssl's original stderr locally."""
from itertools import islice
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


# LEDE include/subdir.mk calls log_make(dir,goal,type,variant,all_variants).
# Keep this recursive make variable literal (not a shell substitution). Only
# this exact call enables native tee + pipefail; other package targets stay quiet.
SELECT = 'BUILD_LOG=$(and $(filter package/feeds/packages/nginx,$(1)),$(filter compile,$(2)),$(filter ssl,$(4)))'
REL = Path("package/feeds/packages/nginx/ssl/compile.txt")
# Emit fixed labels, not arbitrary compiler/source text, paths, environment or commands.
CLASSES = (
    ("ssl modules require the openssl library.", "configure could not use OpenSSL"),
    ("http rewrite module requires the pcre library.", "configure could not use PCRE"),
    ("http gzip module requires the zlib library.", "configure could not use zlib"),
    ("invalid value in --with-ld-opt=", "configure rejected linker flags"),
    ("can not define", "configure type detection failed"),
    ("nginx-naxsi/naxsi_src/config was found", "configure missing NAXSI module metadata"),
    ("nginx-ubus-module/config was found", "configure missing ubus module metadata"),
    ("nginx-headers-more/config was found", "configure missing headers-more module metadata"),
    ("[-werror=stringop-overflow", "compiler rejected potential string overflow"),
    ("[-werror=stringop-truncation", "compiler rejected potentially truncated string"),
    ("[-werror=pointer-sign", "compiler rejected differing pointer signedness"),
    ("[-werror=unused-variable", "compiler rejected unused variable"),
    ("[-werror=return-type", "compiler rejected function return type"),
    ("[-werror=pointer-arith", "compiler rejected pointer arithmetic"),
    ("[-werror=sign-compare", "compiler rejected differing integer signedness"),
    ("[-werror=format", "compiler rejected format-string warning"),
    ("[-werror=maybe-uninitialized", "compiler rejected possible uninitialized value"),
    ("permission denied", "tool reported permission denied"),
    ("operation not permitted", "tool reported operation not permitted"),
    ("read-only file system", "tool reported read-only filesystem"),
    ("file format not recognized", "linker did not recognize object format"),
    ("relocation truncated", "linker rejected relocation"),
    ("cannot open output file", "linker could not open output"),
    ("unrecognized command-line option", "compiler rejected command-line option"),
    ("cannot execute", "tool could not execute subprocess"),
    ("segmentation fault", "tool reported segmentation fault"),
    ("no such file or directory", "file or header missing"),
    ("undefined reference", "unresolved linker symbol"),
    ("cannot find -l", "link library missing"),
    ("implicit declaration", "undeclared function"),
    ("undeclared", "undeclared identifier"),
    ("unknown type name", "unknown type"),
    ("deprecated", "deprecated interface"),
    ("incompatible", "type or ABI mismatch"),
    ("is not found", "configure prerequisite not found"),
    ("requires the", "configure dependency required"),
    ("can not detect", "configure feature detection failed"),
    ("cannot detect", "configure feature detection failed"),
    ("cannot specify", "invalid compiler arguments"),
    ("no space left on device", "disk full"),
    ("killed", "tool process killed"),
)
LOC = re.compile(r"(?:^|/)(ngx_[a-z0-9_]{1,48}\.[ch]|naxsi_(?:utils|runtime|skeleton)\.c|ubus_utility\.c|libubox/(?:blobmsg|blob|utils)\.h):([1-9][0-9]{0,5})(?::[0-9]{1,4})?: (?:fatal )?error:", re.ASCII)
ERROR = re.compile(r"(?:^|: )(?:fatal )?error:|undefined reference|cannot find -l|no space left on device|killed signal|segmentation fault|permission denied|operation not permitted|read-only file system|cannot open output file|file format not recognized|relocation truncated|cannot execute", re.I)
# Strip only terminal SGR sequences, not arbitrary escape-controlled text.
SGR = re.compile(rb"\x1b\[[0-9;:]{0,32}m")
ORIGINS = (
    (r"(?:^|/)ccache: (?:fatal )?error:", "ccache reported an error"),
    (r"(?:^|/)collect2: (?:fatal )?error:", "compiler link driver reported an error"),
    (r"(?:^|/)(?:[a-z0-9_+-]+-)?ld(?:\.bfd|\.lld)?:", "linker reported an error"),
    (r"(?:^|/)(?:[a-z0-9_+-]+-)?(?:gcc|g\+\+|cc1|cc1plus)(?:\.bin)?:", "compiler driver reported an error"),
    (r"(?:^|/)configure:", "configure reported an error"),
    (r"^(?:cp|install|mv|chmod|strip|sstrip|patchelf):", "package file utility reported an error"),
)
SOURCES = frozenset(("naxsi_utils.c", "naxsi_runtime.c", "naxsi_skeleton.c",
                     "ngx_http_ubus_module.c", "ubus_utility.c",
                     "libubox/blobmsg.h", "libubox/blob.h", "libubox/utils.h", "ngx_config.h", "ngx_core.h", "ngx_string.c", "ngx_palloc.c",
                     "ngx_connection.c", "ngx_event_openssl.c", "ngx_event_openssl.h",
                     "ngx_event_openssl_stapling.c", "ngx_http.c", "ngx_http_request.c",
                     "ngx_http_core_module.c", "ngx_http_ssl_module.c", "ngx_regex.c",
                     "ngx_http_naxsi_module.c", "ngx_http_headers_more_filter_module.c"))
KNOWN = ('openssl/ssl.h', 'openssl/evp.h', 'pcre.h', 'pcre2.h', 'zlib.h', 'libubus.h', 'libubox/blobmsg.h')
MAX_BYTES = 4 * 1024 * 1024
MAKE_FAILURE = re.compile(rb"^make(?:\[[0-9]+\])?: \*\*\* ")
TARGETS = (
    (b"objs/addon/naxsi_src/naxsi_", "make reported a failed NAXSI object"),
    (b"objs/addon/src/ngx_http_ubus_module.o", "make reported a failed ubus module object"),
    (b"objs/addon/src/ubus_utility.o", "make reported a failed ubus helper object"),
    (b"objs/addon/src/ngx_http_headers_more", "make reported a failed headers-more object"),
    (b"objs/nginx]", "make reported a failed nginx link target"),
    (b"/.configured_", "make reported a failed OpenWrt configure stamp"),
    (b"/.built]", "make reported a failed OpenWrt build/install stamp"),
    (b"/.pkgdir/", "make reported a failed package staging target"),
    (b"/.prepared_", "make reported a failed OpenWrt prepare stamp"),
)


def summaries(stream):
    # Last 4 MiB only, bounded input, per-line size, count and output length.
    start = max(0, stream.seek(0, 2) - MAX_BYTES)
    stream.seek(start)
    data = stream.read(MAX_BYTES)
    lines = [SGR.sub(b"", line) for line in data.split(b'\n')[bool(start):]]
    if not any(MAKE_FAILURE.match(s[:128]) for s in lines):
        return []
    found = []
    groups = set()
    hints = []
    generated = False
    detected = {}
    for s in lines:
        if len(s) > 3072:
            # Keep recognizable origin and final diagnostic option from long
            # compiler lines. No arbitrary part of the line is ever emitted.
            s = s[:1536] + b" " + s[-1536:]
        line = s.decode("utf-8", "replace")
        # Facts from a bounded failing log, not extra configure/make execution.
        if s == b"creating objs/Makefile":
            generated = True
        m = re.fullmatch(rb"checking for (OpenSSL|PCRE|zlib) library(?: in .{0,200})? \.\.\. (found|not found)", s)
        if m:
            detected[m[1]] = m[2]
        if MAKE_FAILURE.match(s):
            for target, label in TARGETS:
                if target in s and label not in hints:
                    hints.append(label)
        if not ERROR.search(line):
            continue
        msg = line.lower()
        # This upstream patch intentionally ignores generic configure argv.
        # A following real configure/make failure is what matters.
        if re.match(r"^\./configure: error: ignoring invalid option ", msg):
            continue
        kind = next((label for key, label in CLASSES if key in msg), None)
        if kind is None:
            kind = next((label for pattern, label in ORIGINS if re.search(pattern, msg)), "tool reported an error")
        loc = LOC.search(line)
        # Name only fixed source identifiers; strip the approved libubox component
        # separator from display so no filesystem path is emitted.
        approved = loc and loc[1] in SOURCES
        name = loc[1].replace("/", " ") if approved else ""
        fileloc = (f" at {name}:{loc[2]}" if approved else f" at nginx source line {loc[2]}") if loc else ""
        header = next((s for s in KNOWN if s + ':' in msg), None) if kind == "file or header missing" else None
        item = kind + fileloc + (f" ({header})" if header else "")
        group = (kind, name, header) if approved and kind != "tool reported an error" else item
        if group not in groups and len(found) < 8:
            groups.add(group)
            found.append(item)
    if not found:
        found.append("failed; no recognized compiler/configure diagnostic in retained window")
    # Prefer specific category/source details, then report a fixed failed object if
    # the compiler did not identify it. Never print the shell command/target text.
    if start:
        hints.append("package diagnostic log exceeded retained window")
    if generated:
        hints.append("configure reached nginx makefile generation")
    else:
        for component in (b"OpenSSL", b"PCRE", b"zlib"):
            if detected.get(component) == b"not found":
                hints.append(f"last recorded {component.decode('ascii')} configure check: not found")
    for hint in hints:
        if len(found) < 8 and hint not in found:
            found.append(hint)
    return found



def phase_hint(root):
    """Report only presence of OpenWrt's exact local package state markers.

    No log, generated Makefile, environment, or ELF bytes are read. Require
    exactly one real nginx-ssl build directory and ignore symlinked paths.
    """
    parent = root / "build_dir" / "target-aarch64_generic_musl" / "nginx-ssl"
    for path in (parent.parent.parent, parent.parent, parent):
        if path.is_symlink() or not path.is_dir():
            return "native package phase markers unavailable"
    dirs = []
    entries = list(islice(parent.iterdir(), 17))
    if len(entries) > 16:
        return "native package phase markers unavailable"
    for path in entries:
        if re.fullmatch(r"nginx-[0-9][a-zA-Z0-9.+_~-]{0,63}", path.name) and not path.is_symlink() and path.is_dir():
            dirs.append(path)
    if len(dirs) != 1:
        return "native package phase markers unavailable"
    package = dirs[0]

    def marker(path):
        return not path.is_symlink() and path.is_file()

    # In LEDE include/package.mk the configure stamp is touched only
    # after Build/Configure + hooks. The .built stamp follows both
    # Build/Compile and Build/Install + hooks.
    if marker(package / ".built"):
        return "native build/install completion stamp present"
    if marker(package / ".built_check"):
        objs = package / "objs"
        if not objs.is_symlink() and objs.is_dir() and marker(objs / "nginx"):
            return "native build/install started; nginx binary file present; completion stamp absent"
        return "native build/install started; completion stamp absent"
    configured = any(marker(p) for p in islice(package.glob(".configured_*"), 16))
    if configured:
        return "native configure completion stamp present; build/install start stamp absent"
    return "native configure completion stamp absent"


def main(jobs):
    if not re.fullmatch(r"[1-9][0-9]{0,3}", jobs):
        raise ValueError("invalid parallel job count")
    for label, path in (("source", "."), ("packages", "feeds/packages")):
        result = subprocess.run(["git", "-C", path, "rev-parse", "--verify", "HEAD"],
                                capture_output=True, check=False)
        pin = result.stdout.strip()
        if result.returncode == 0 and re.fullmatch(rb"[0-9a-f]{40}", pin):
            print(f"R66S LEDE {label} commit: {pin.decode('ascii')}", flush=True)
    with tempfile.TemporaryDirectory(prefix="r66s-nginx-", dir=os.environ.get("RUNNER_TEMP")) as tmp:
        rc = subprocess.run(["make", "CCACHE_COMPILERCHECK=content", "-j" + jobs,
                             "BUILD_LOG_DIR=" + tmp, SELECT]).returncode
        if rc:
            # Diagnostic errors must not replace the original build exit status.
            try:
                with (Path(tmp) / REL).open("rb") as stream:
                    messages = summaries(stream)
                    for msg in messages:
                        print("R66S LEDE nginx/ssl: " + msg, flush=True)
                    if messages:
                        print("R66S LEDE nginx/ssl: " + phase_hint(Path.cwd()), flush=True)
            except FileNotFoundError:
                pass  # A different package can fail before nginx is reached.
            except OSError:
                print("R66S LEDE nginx/ssl: diagnostic unavailable", flush=True)
        return rc if rc >= 0 else 128 - rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
