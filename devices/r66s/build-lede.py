#!/usr/bin/env python3
"""Run the normal parallel build once; retain just nginx/ssl's original stderr locally."""
import hashlib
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
INSTALL_REL = Path("package-install.log")
# Preserve LEDE's existing package/flags-install=-j1 (rootfs installation only).
# The stampfile macro expands this in its recursive make recipe. Redirection and
# V=s therefore affect only package/install, not world or package compilation.
INSTALL_SELECT = 'package/flags-install=-j1 V=s >"$(BUILD_LOG_DIR)/package-install.log" 2>&1'
INSTALL_RULES = {
    "package/Makefile": "061d68d299eee83de3d52519af5a7f28a6b90ae129c2546b505d05400553d148",
    "include/subdir.mk": "3896d8f3b9f95cd8ec3ff8283f475746c48c60137e422d3158d6b62f8ce7a513",
    "include/verbose.mk": "204f7e7ffb07f151cec7b9c2c5dea7f3b1d4e6bec0e0715e5ed1f1a367a3fbc6",
}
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
    ("cannot stat", "package file operation could not locate source"),
    ("strip command not defined", "package strip command missing"),
    ("has no control subdirectory", "ipkg-build CONTROL directory missing"),
    ("contains illegal characters", "ipkg-build rejected package name"),
    ("file modes must use absolute path", "ipkg-build rejected file modes"),
    ("unable to resolve uid", "ipkg-build could not resolve package user"),
    ("unable to resolve gid", "ipkg-build could not resolve package group"),
    ("ipkg-build: please fix the above errors", "ipkg-build rejected package metadata"),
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
ERROR = re.compile(r"\*\*\* error:|(?:^|: )(?:fatal )?error:|undefined reference|cannot find -l|no space left on device|killed signal|segmentation fault|permission denied|operation not permitted|read-only file system|cannot open output file|file format not recognized|relocation truncated|cannot execute|cannot stat|no such file or directory|strip command not defined|ipkg-build: please fix the above errors", re.I)
# Strip only terminal SGR sequences, not arbitrary escape-controlled text.
SGR = re.compile(rb"\x1b\[[0-9;:]{0,32}m")
ORIGINS = (
    (r"(?:^|/)ccache: (?:fatal )?error:", "ccache reported an error"),
    (r"(?:^|/)collect2: (?:fatal )?error:", "compiler link driver reported an error"),
    (r"(?:^|/)(?:[a-z0-9_+-]+-)?ld(?:\.bfd|\.lld)?:", "linker reported an error"),
    (r"(?:^|/)(?:[a-z0-9_+-]+-)?(?:gcc|g\+\+|cc1|cc1plus)(?:\.bin)?:", "compiler driver reported an error"),
    (r"(?:^|/)configure:", "configure reported an error"),
    (r"(?:^|/)(?:[a-z0-9_+-]+-)?(?:strip|sstrip|objcopy|readelf)(?:\.bin)?:", "package ELF scan/strip utility reported an error"),
    (r"^\*\*\* error: directory .* does not exist", "ipkg-build package directory missing"),
    (r"^(?:cp|install|mv|chmod|patchelf):", "package file utility reported an error"),
)
SOURCES = frozenset(("naxsi_utils.c", "naxsi_runtime.c", "naxsi_skeleton.c",
                     "ngx_http_ubus_module.c", "ubus_utility.c",
                     "libubox/blobmsg.h", "libubox/blob.h", "libubox/utils.h", "ngx_config.h", "ngx_core.h", "ngx_string.c", "ngx_palloc.c",
                     "ngx_connection.c", "ngx_event_openssl.c", "ngx_event_openssl.h",
                     "ngx_event_openssl_stapling.c", "ngx_http.c", "ngx_http_request.c",
                     "ngx_http_core_module.c", "ngx_http_ssl_module.c", "ngx_regex.c",
                     "ngx_http_naxsi_module.c", "ngx_http_headers_more_filter_module.c"))
KNOWN = ('openssl/ssl.h', 'openssl/evp.h', 'pcre.h', 'pcre2.h', 'zlib.h', 'libubus.h', 'libubox/blobmsg.h')
# Public package names and SONAMEs only. Never print a name derived
# from an arbitrary log line/ELF string even when it looks plausible.
PACKAGES = ("nginx-ssl", "nginx", "nginx-mod-luci")
LIBRARIES = frozenset((
    "libc.so", "libgcc_s.so.1", "libpthread.so.0", "libdl.so.2", "librt.so.1",
    "libatomic.so.1", "libm.so.6", "libssp.so.0", "libcrypt.so.1",
    "libssl.so.3", "libcrypto.so.3", "libpcre.so.1", "libpcre2-8.so.0",
    "libz.so.1", "libubus.so.20260628", "libubox.so.20260721",
    "libblobmsg_json.so.20260721", "libjson-c.so.5",
    "liblua.so.5.1", "libxml2.so.2", "libxslt.so.1", "libexslt.so.0",
    "libbrotlienc.so.1", "libbrotlidec.so.1", "libbrotlicommon.so.1",
))
LIBRARY_BYTES = frozenset(lib.encode("ascii") for lib in LIBRARIES)
MISSING_HEADER = re.compile(rb"^Package (nginx-ssl|nginx|nginx-mod-luci) is missing dependencies for the following libraries:$")
SONAME = re.compile(rb"^lib[a-zA-Z0-9_.+-]{1,90}\.so(?:\.[a-zA-Z0-9_.+-]{1,32})?$")
MAX_META = 16 * 1024


def library_summary(lines):
    """Return only known public SONAMEs, plus count of unclassified entries."""
    entries = set(lines)
    approved = sorted(s.decode("ascii") for s in entries if s in LIBRARY_BYTES)
    unknown = len(entries) - len(approved)
    parts = []
    if approved:
        parts.append(", ".join(approved))
    if unknown:
        parts.append(f"{unknown} unclassified entries")
    return "; ".join(parts) if parts else "none"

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
    missing_package = None
    missing_groups = {}
    for s in lines:
        if len(s) > 3072:
            # Keep recognizable origin and final diagnostic option from long
            # compiler lines. No arbitrary part of the line is ever emitted.
            s = s[:1536] + b" " + s[-1536:]
        # The exact LEDE CheckDependencies message contains no "error:".
        # Consume only a bounded sequence of library names after that header.
        missing_match = MISSING_HEADER.fullmatch(s)
        if missing_match:
            missing_package = missing_match[1].decode("ascii")
            missing_groups.setdefault(missing_package, [])
        elif missing_package is not None:
            if SONAME.fullmatch(s) and len(missing_groups[missing_package]) < 128:
                missing_groups[missing_package].append(s)
            else:
                missing_package = None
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
    packaging = [f"package dependency check failed for {pkg}: {library_summary(names)}"
                 for pkg, names in missing_groups.items()]
    found = (packaging + found)[:8]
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



def package_dir(root):
    """Require exactly one real nginx-ssl build directory; never follow links."""
    parent = root / "build_dir" / "target-aarch64_generic_musl" / "nginx-ssl"
    for path in (parent.parent.parent, parent.parent, parent):
        if path.is_symlink() or not path.is_dir():
            return None
    dirs = []
    entries = list(islice(parent.iterdir(), 17))
    if len(entries) > 16:
        return None
    for path in entries:
        if re.fullmatch(r"nginx-[0-9][a-zA-Z0-9.+_~-]{0,63}", path.name) and not path.is_symlink() and path.is_dir():
            dirs.append(path)
    if len(dirs) != 1:
        return None
    return dirs[0]

def phase_hint(root):
    """Report presence only of OpenWrt's native build/install state markers."""
    package = package_dir(root)
    if package is None:
        return "native package phase markers unavailable"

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


def bounded_lines(path):
    if path.is_symlink() or not path.is_file():
        return None
    with path.open("rb") as stream:
        data = stream.read(MAX_META + 1)
    if len(data) > MAX_META:
        return None
    lines = [line.strip() for line in data.splitlines() if line.strip()]
    return lines if len(lines) <= 128 else None


def elf_needed(path):
    """Read dynamic metadata with host readelf; never execute a firmware binary."""
    if path.is_symlink() or not path.is_file() or not 64 <= path.stat().st_size <= 32 * 1024 * 1024:
        return None
    with path.open("rb") as stream:
        header = stream.read(20)
    # ELF64 little-endian AArch64, not host executable or arbitrary data.
    if header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\xb7\x00":
        return None
    try:
        with tempfile.TemporaryFile() as output:
            result = subprocess.run(["/usr/bin/readelf", "-d", "--", str(path)], stdout=output,
                                    stderr=subprocess.DEVNULL, timeout=5, check=False)
            output.seek(0)
            data = output.read(MAX_META + 1)
            if result.returncode or len(data) > MAX_META:
                return None
    except (OSError, subprocess.TimeoutExpired):
        return None
    names = re.findall(rb"\(NEEDED\)[^\r\n]*?\[([^\r\n\]]{1,512})\]", data)
    return names if len(names) <= 128 else None


def real_dirs(root, parts):
    for part in parts:
        root = root / part
        if root.is_symlink() or not root.is_dir():
            return None
    return root


def packaging_evidence(root):
    """Inspect only exact local package metadata after failure; no new make."""
    evidence = []
    info = real_dirs(root, ("staging_dir", "target-aarch64_generic_musl", "pkginfo"))
    if info is not None:
        for pkg in PACKAGES:
            missing = bounded_lines(info / (pkg + ".missing"))
            if missing:
                evidence.append(f"native {pkg} missing dependency record: {library_summary(missing)}")
        provided = bounded_lines(info / "nginx-ssl.provides")
        evidence.append("native nginx-ssl dependency provider record " +
                        ("available" if provided is not None else "unavailable"))
    else:
        provided = None
        evidence.append("native package dependency records unavailable")
    package = package_dir(root)
    if package is None:
        return evidence
    pkgdir = real_dirs(package, (".pkgdir",))
    marker = pkgdir / "nginx-ssl.installed" if pkgdir is not None else None
    evidence.append("native nginx-ssl package staging install marker " +
                    ("present" if marker is not None and not marker.is_symlink() and marker.is_file() else "absent"))
    installed = real_dirs(package, ("ipkg-install", "usr", "sbin"))
    needed = elf_needed(installed / "nginx") if installed is not None else None
    if needed is None:
        evidence.append("native installed AArch64 nginx dependency metadata unavailable")
    else:
        evidence.append("native installed nginx ELF NEEDED: " + library_summary(needed))
        if provided is not None:
            evidence.append("native nginx ELF NEEDED not listed in provider record: " +
                            library_summary(set(needed) - set(provided)))
    return evidence


def install_capture_supported(root, log_dir):
    # The known recipe supplies the exact native -j1 flag and capture location.
    # Unknown upstream rules or unsuitable paths must not change make behavior.
    if not re.fullmatch(r"/[a-zA-Z0-9._/-]+", str(log_dir), re.ASCII):
        return False
    try:
        for filename, expected in INSTALL_RULES.items():
            path = root / filename
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
                return False
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                return False
        return True
    except OSError:
        return False


PACKAGE_NAME = rb"[a-z0-9][a-z0-9+_.-]{0,63}"
PACKAGE_FIELD = re.compile(rb"^Package: (" + PACKAGE_NAME + rb")$")
SELECTED_PACKAGE = re.compile(rb"^CONFIG_PACKAGE_(" + PACKAGE_NAME + rb")=y$")
VERSION = r"[0-9]{1,8}(?:[.+][0-9]{1,8}){0,5}(?:-r[0-9]{1,8})?"
CONSTRAINT = re.compile(r"^(?:>=|<=|=|>|<|~)" + VERSION + r"$")
PKG_TOKEN = re.compile(r"[a-z0-9][a-z0-9+_.-]{0,95}(?:[<>=~]{1,2}[0-9][a-zA-Z0-9.+_~-]{0,47})?", re.ASCII)


def metadata_lines(path, limit):
    if path.is_symlink() or not path.is_file():
        return []
    try:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        return data.splitlines() if len(data) <= limit else []
    except OSError:
        return []


def install_package_names(root):
    """Names validated against both the generated source declarations and build intent.

    Do not print arbitrary text from logs or .config values. Exact public
    package identifiers in .packageinfo can be named; ABI suffixes are only
    admitted if also present in the native install list.
    """
    tmp = real_dirs(root, ("tmp",))
    if tmp is None:
        return set()
    declared = {m[1].decode("ascii") for line in metadata_lines(tmp / ".packageinfo", 16 * 1024 * 1024)
                if (m := PACKAGE_FIELD.fullmatch(line))}
    if len(declared) > 20000:
        return set()
    selected = {m[1].decode("ascii") for line in metadata_lines(root / ".config", 2 * 1024 * 1024)
                if (m := SELECTED_PACKAGE.fullmatch(line))}
    allowed = set(declared)
    for line in metadata_lines(tmp / "apk_install_list", 2 * 1024 * 1024):
        for raw in line.split():
            if not re.fullmatch(PACKAGE_NAME, raw):
                continue
            name = raw.decode("ascii")
            if name in declared or name in selected:
                allowed.add(name)
                continue
            # LEDE ABI package names can append a numeric suffix. Only expose
            # the exact suffix when the base name is independently declared.
            for size in range(1, min(13, len(name) - 1) + 1):
                if name[:-size] in declared and re.fullmatch(r"-?[0-9]{1,12}", name[-size:]):
                    allowed.add(name)
                    break
    return allowed


def recognized_packages(line, allowed):
    """Recognize actual package names and strictly numeric version constraints."""
    names = []
    for m in PKG_TOKEN.finditer(line):
        # Never recover a token from a filesystem path or URL.
        if m.start() and line[m.start() - 1] in "/:":
            continue
        token = m[0].rstrip(".,;")
        plain = re.split(r"[<>=~]", token, maxsplit=1)[0]
        constraint = token[len(plain):]
        # APK renders package-version in relation and overwrite diagnostics.
        name = plain if plain in allowed else ""
        if not name:
            for pos in range(len(plain) - 1, 0, -1):
                if plain[pos] == "-" and plain[:pos] in allowed and re.fullmatch(VERSION, plain[pos + 1:]):
                    name = plain[:pos]
                    break
        if name:
            item = name + (constraint if CONSTRAINT.fullmatch(constraint) else "")
            if item not in names:
                names.append(item)
        if len(names) >= 6:
            break
    return ", ".join(names) if names else "unclassified package identifier(s)"


def install_summaries(stream, allowed):
    """Bounded classification of the one private package/install invocation."""
    start = max(0, stream.seek(0, 2) - MAX_BYTES)
    stream.seek(start)
    lines = stream.read(MAX_BYTES).split(b"\n")[bool(start):]
    found = []
    subject = ""
    saw_error = False

    def add(message):
        if message not in found and len(found) < 12:
            found.append(message)

    for raw in lines:
        if len(raw) > 4096:
            raw = raw[:2048] + b" " + raw[-2048:]
        line = SGR.sub(b"", raw).decode("utf-8", "replace")
        lower = line.lower()
        if MAKE_FAILURE.match(raw) or re.match(r"^error:", lower):
            saw_error = True
        # The native APK solver prints indented relation groups after its
        # explicit failure header. Nothing outside those groups is copied.
        if lower.startswith("error: unable to select packages:"):
            add("APK solver could not select packages")
            continue
        if "APK solver could not select packages" in found:
            header = re.fullmatch(r"  ([^:]{1,180}):", line)
            if header:
                subject = recognized_packages(header[1], allowed)
                if "(no such package)" in lower:
                    add("APK missing package: " + subject)
                continue
            relation = re.match(r"^\s{4,}(breaks|satisfies|required by|conflicts):\s+(.{1,2048})$", line)
            if relation:
                values = recognized_packages(relation[2], allowed)
                add("APK " + relation[1] + ": " + (subject + "; " if subject else "") + values)
                continue
        if lower.startswith("error:") and "trying to overwrite" in lower and "owned by" in lower:
            first, sep, rest = lower.partition(": trying to overwrite")
            owner = rest.rpartition(" owned by ")[2]
            if sep:
                add("APK file ownership conflict: " + recognized_packages(first, allowed) +
                    " / " + recognized_packages(owner, allowed))
            continue
        postinst = re.search(r"postinst script (.{1,512}) has failed with exit code ([0-9]{1,3})", line)
        if postinst:
            saw_error = True
            # Only basename can identify an actual package; the path is private.
            basename = postinst[1].rsplit("/", 1)[-1].split(".post", 1)[0]
            add("rootfs package post-install script failed: " + recognized_packages(basename, allowed) +
                "; exit code " + postinst[2])
            continue
        if lower.startswith("error:"):
            if "signature" in lower or "untrusted" in lower:
                add("APK repository/package signature check failed")
            elif "package mentioned in index not found" in lower:
                add("APK indexed package file unavailable: " + recognized_packages(line, allowed))
            elif "dependency format is invalid" in lower:
                add("APK dependency metadata rejected")
            elif "no such package" in lower:
                add("APK missing package: " + recognized_packages(line, allowed))
            elif "unable to" in lower or "failed" in lower:
                add("APK or rootfs operation failed")
            else:
                add("APK or rootfs reported an error")
            continue
        if re.match(r"^(?:tar|gzip|cp|mv|chmod|rm|mkdir):", lower) and re.search(
                r"error|failed|cannot|no such file|permission denied|not found", lower):
            saw_error = True
            add("rootfs file/archive operation failed")
    if not saw_error:
        return []
    if not found:
        found.append("package/install failed; no recognized diagnostic in retained window")
    if start and len(found) < 12:
        found.append("package/install diagnostic log exceeded retained window")
    return found


def main(jobs):
    if not re.fullmatch(r"[1-9][0-9]{0,3}", jobs):
        raise ValueError("invalid parallel job count")
    # The configure step repaired active feed ownership before defconfig.
    # Verify the *effective* native package metadata and selection before
    # spending hours compiling an APK image.
    config = Path(".config")
    if config.is_file() and "CONFIG_USE_APK=y" in config.read_text().splitlines():
        helper = Path(__file__).resolve().parents[2] / "diy_part/immortalwrt_diy/fix-file-ownership.py"
        verify = subprocess.run([sys.executable, str(helper), "verify"], check=False)
        if verify.returncode:
            return verify.returncode if verify.returncode >= 0 else 128 - verify.returncode
    for label, path in (("source", "."), ("packages", "feeds/packages")):
        result = subprocess.run(["git", "-C", path, "rev-parse", "--verify", "HEAD"],
                                capture_output=True, check=False)
        pin = result.stdout.strip()
        if result.returncode == 0 and re.fullmatch(rb"[0-9a-f]{40}", pin):
            print(f"R66S LEDE {label} commit: {pin.decode('ascii')}", flush=True)
    with tempfile.TemporaryDirectory(prefix="r66s-nginx-", dir=os.environ.get("RUNNER_TEMP")) as tmp:
        args = ["make", "CCACHE_COMPILERCHECK=content", "-j" + jobs, "BUILD_LOG_DIR=" + tmp, SELECT]
        install_capture = install_capture_supported(Path.cwd(), Path(tmp))
        if install_capture:
            args.append(INSTALL_SELECT)
        rc = subprocess.run(args).returncode
        if rc:
            # Diagnostic errors must not replace the original build exit status.
            try:
                with (Path(tmp) / REL).open("rb") as stream:
                    messages = summaries(stream)
                    for msg in messages:
                        print("R66S LEDE nginx/ssl: " + msg, flush=True)
                    if messages:
                        root = Path.cwd()
                        phase = phase_hint(root)
                        print("R66S LEDE nginx/ssl: " + phase, flush=True)
                        if phase == "native build/install completion stamp present":
                            for msg in packaging_evidence(root):
                                print("R66S LEDE nginx/ssl: " + msg, flush=True)
            except FileNotFoundError:
                pass  # A different package can fail before nginx is reached.
            except OSError:
                print("R66S LEDE nginx/ssl: diagnostic unavailable", flush=True)
            if install_capture:
                try:
                    with (Path(tmp) / INSTALL_REL).open("rb") as stream:
                        for msg in install_summaries(stream, install_package_names(Path.cwd())):
                            print("R66S LEDE package/install: " + msg, flush=True)
                except FileNotFoundError:
                    pass  # Install was not reached.
                except OSError:
                    print("R66S LEDE package/install: diagnostic unavailable", flush=True)
            else:
                print("R66S LEDE package/install: scoped capture unavailable (upstream rules differ)", flush=True)
        return rc if rc >= 0 else 128 - rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
