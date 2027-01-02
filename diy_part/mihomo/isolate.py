#!/usr/bin/env python3
"""Apply the reviewed Mihomo isolation as one atomic source patch.

Recognize exact FCHomo prepare semantics rather than the changing whole
Makefile hash. Preserve ordinary safe version/title metadata and standalone
comments outside recipes. Executable, dependency or include drift requires
review; no fuzzing or broad deletion of an unknown build hook.
"""
import difflib
import hashlib
from pathlib import Path
import re
import stat
import subprocess
import sys

PACKAGE = "luci-app-fchomo/Makefile"
HEADER = f"diff --git a/{PACKAGE} b/{PACKAGE}\n"
OLD = "PKG_UNPACK=$(CURDIR)/.prepare.sh $(PKG_NAME) $(CURDIR) $(PKG_BUILD_DIR)\n"
LOCAL = "PKG_UNPACK=/usr/bin/python3 $(CURDIR)/prepare-assets.py $(CURDIR) $(PKG_BUILD_DIR)\n"

# The tiny upstream hook appeared at small 81402cc (two Make dollars),
# then e57c031 (four, to survive the extra make expansion).
HOOK_PREFIX = "HM_MD5_LINK:=htdocs/luci-static/resources/fchomo/md5.js\n" + OLD + "\n"
HOOK_BODY = (
    "define Build/Prepare/luci-app-fchomo\n"
    "\t@set -e; \\\n"
    '\tsrc="@D@(readlink -f "$(CURDIR)/$(HM_MD5_LINK)")"; \\\n'
    '\tsrc="@D@{src/.js/.min.js}"; \\\n'
    '\ttest -f "@D@src"; \\\n'
    '\trm -f "$(PKG_BUILD_DIR)/$(HM_MD5_LINK)"; \\\n'
    '\t$(INSTALL_DATA) "@D@src" "$(PKG_BUILD_DIR)/$(HM_MD5_LINK)";\n'
    "endef\n"
)
UPSTREAM_BLOCKS = tuple(HOOK_PREFIX + HOOK_BODY.replace("@D@", "$" * n) for n in (2, 4)) + (OLD,)
MD5_SHA = "3b4dd2bf7fdc987d9964126fa872e2b485a397f34402a2c6e650bd09c8972938"
# Reviewed pre/post-hook recipe outside the prep block. Only inert top-level
# metadata/comments/blank lines are normalized; complete recipe bodies and
# continued logical lines remain byte-bound.
REMAINDER_SHA = "e2b5e9103b895640763109e360ce90bfdd40dcca7b84f95ddb496bbac5722d08"

META = re.compile(r"^(LUCI_TITLE|PKG_VERSION|PKG_RELEASE)[ \t]*:?=[ \t]*([^\n]+)\n$")
TITLE = re.compile(r"[\w .,!()?+:/-]+")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+~-]*")


def remainder_digest(text):
    lines = text.splitlines(keepends=True)
    keep = []
    seen = set()
    in_define = False
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if in_define:
            keep.append(line)
            if line == "endef\n":
                in_define = False
            continue
        if line.startswith("define "):
            in_define = True
            keep.append(line)
            continue
        # A backslash-newline can join a comment or metadata assignment to
        # a later executable line. Never normalize these logical blocks.
        if line.endswith("\\\n"):
            block = [line]
            while block[-1].endswith("\\\n"):
                if i == len(lines):
                    raise ValueError("unterminated FCHomo logical line")
                block.append(lines[i])
                i += 1
            keep.extend(block)
            continue
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = META.fullmatch(line)
        if m:
            name, value = m.groups()
            allowed = TITLE if name == "LUCI_TITLE" else VERSION
            if name in seen or not allowed.fullmatch(value):
                raise ValueError("unknown FCHomo metadata")
            seen.add(name)
            continue
        keep.append(line)
    if in_define or "LUCI_TITLE" not in seen:
        raise ValueError("missing FCHomo recipe structure")
    return hashlib.sha256("".join(keep).encode("utf-8")).hexdigest()


def normalize_recipe(text):
    if "\r" in text or "\0" in text or not text.endswith("\n"):
        raise ValueError("unexpected FCHomo recipe encoding")
    for block in (*UPSTREAM_BLOCKS, LOCAL):
        # The old one-line assignment is also inside the known hook.
        # Match the complete hook first, and require beginning-of-line.
        match = list(re.finditer(r"(?m)^" + re.escape(block), text))
        if len(match) != 1:
            continue
        m = match[0]
        before, after = text[:m.start()], text[m.end():]
        # Keep PKG_UNPACK at the reviewed top-level preparation slot:
        # after conffiles ends and before postinst/luci.mk. Merely obtaining
        # the same remainder by moving a hook into a recipe is not safe.
        conffiles = before.rfind("define Package/luci-app-fchomo/conffiles\n")
        if (conffiles < 0 or before.rfind("\nendef\n") < conffiles
                or "define Package/luci-app-fchomo/postinst\n" in before
                or "define Package/luci-app-fchomo/postinst\n" not in after):
            raise ValueError("unexpected FCHomo preparation position")
        remainder = before + after
        if remainder_digest(remainder) != REMAINDER_SHA:
            raise ValueError("unknown FCHomo executable or dependency drift")
        return text[:m.start()] + LOCAL + text[m.end():], block == LOCAL
    raise ValueError("unknown FCHomo preparation hook")


def clashoo_patch(patch):
    sections = re.split(r"(?m)(?=^diff --git )", patch)
    matching = [s for s in sections if s.startswith(HEADER)]
    if len(matching) != 1 or sections[0]:
        raise ValueError("unexpected project isolation patch structure")
    # Keep every other file hunk, even those after FCHomo, verbatim.
    return "".join(s for s in sections if not s.startswith(HEADER))


# Only the reviewed 1.34 RPC layout may use a different last context line.
# A backend-only release existed briefly before its matching LuCI package.
# Pin the specific executable files that implement its new selection,
# download and staging paths, not release metadata or unrelated packages.
RPC = "luci-app-clashoo/root/usr/share/rpcd/ucode/luci.clashoo"
INIT = "clashoo/files/etc/init.d/clashoo"
SHARE = "clashoo/files/usr/share/clashoo/"
CONCORD_FILES = {
    INIT: ("a5a5afdfb926b26b120fcfab4aab3b8e4412dc6b0a41b6413160c3df3fcc3f8b",
           "064c9ba8297333024f1b748e9979e9a16b1ab36d591790342ae6515a7791bc31"),
    SHARE + "update/core_download.sh": ("82509c8b77a720b0f3c17eba58d939155b36e93610190f5d0af90fb2bc7b65e1",
                                        "44f0d5685d66f8eed88b613b46ada94e5fcdeddd13e066155d63e1aa0b7dc1fc"),
    SHARE + "update/component_update.sh": ("5d7ff6af16ec237d67bd2d7881ad5d70512da2af1c7f4638650c575c1e58b74c",
                                           "a58a5bfa696c7ab6de56ba406fd01e7e22f2dd1ece6d66b1bbecd5da82045893"),
    SHARE + "runtime/concord.sh": ("171db549eaf9c4fc986fef7a060393245c869b253891ab4b7749ff860585bd51",) * 2,
    SHARE + "runtime/concord_stage.uc": ("df53ef4684177da14b123f96706838d888442fc5132561202f947e15ef9960c1",) * 2,
}
RPC_OLD = ("9b63e91697339faf94cae1ab20c9cf904b5e0c913ecbf20fcf3cb5d71802af82",
           "9dacb98fec263eaf7c881dc38bca6c59452e77c623ca0b6f3ec7997574854d0a")
RPC_CONCORD = ("79a12a67aa3788b17be566899ed780ab3b3cdff24ff44a3fbf98de7a1cd36be8",
               "50d2dc8e6aae1d52cc567ad7d85190875a1ed7489dd029af58a7b562817a4072")


def regular_source(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("unexpected Clashoo source file type: " + path.name)
    return path.read_bytes()


def variant_patch(feed, patch, already):
    rpc = regular_source(feed / RPC)
    init = regular_source(feed / INIT)
    # Check both halves; a partially removed declaration must not cause a
    # new backend to fall through to the legacy hunk. Patched legacy files
    # also contain the YAML preflight path, which is not a backend marker.
    if (b"CONCORD_BINARY" not in rpc and b"CONCORD_BIN" not in init
            and not any((feed / (SHARE + "runtime") / name).is_symlink() or
                        (feed / (SHARE + "runtime") / name).exists()
                        for name in ("concord.sh", "concord_stage.uc"))):
        return patch
    for path, states in CONCORD_FILES.items():
        if hashlib.sha256(regular_source(feed / path)).hexdigest() != states[already]:
            raise ValueError("unreviewed Concord backend or partial isolation: " + path)
    digest = hashlib.sha256(rpc).hexdigest()
    if digest == RPC_OLD[already]:
        return patch
    if digest != RPC_CONCORD[already]:
        raise ValueError("unreviewed Concord RPC or partial isolation")
    old = " const SINGBOX_BIN_DIR = '/usr/share/clashoo/bin';\n"
    new = " const CONCORD_BINARY = '/usr/share/clashoo/bin/concord';\n"
    if patch.count(old) != 1 or rpc.count((new[1:] + old[1:]).encode()) != 1:
        raise ValueError("unexpected Concord isolation hunk")
    # Same hunk size and number of context lines. The two complete RPC
    # fingerprints above bind the adjacent SINGBOX declaration as well.
    return patch.replace(old, new)


def git_apply(feed, patch, *args, capture=True):
    return subprocess.run(["git", "-C", str(feed), "apply", *args], input=patch.encode("utf-8"),
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE if capture else None, check=False).returncode == 0


def isolate(feed, assets):
    p = feed / PACKAGE
    info = p.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("unexpected FCHomo recipe file type")
    if hashlib.sha256((assets / "md5-lite.min.js").read_bytes()).hexdigest() != MD5_SHA:
        raise ValueError("pinned FCHomo MD5 asset mismatch")
    original = p.read_bytes().decode("utf-8")
    prepared, already = normalize_recipe(original)
    clash = clashoo_patch((assets / "isolate.patch").read_bytes().decode("utf-8"))
    clash = variant_patch(feed, clash, already)
    if already:
        if not git_apply(feed, clash, "--reverse", "--check"):
            raise ValueError("partial or unknown Mihomo isolation state")
        return
    delta = HEADER + "".join(difflib.unified_diff(original.splitlines(True), prepared.splitlines(True),
                                                   fromfile="a/" + PACKAGE, tofile="b/" + PACKAGE))
    combined = clash + delta
    # Check AND apply the complete patch in one git invocation each. No
    # mutation on unknown FCHomo or Clashoo drift/partial application.
    if not git_apply(feed, combined, "--check"):
        raise ValueError("partial or unknown Mihomo isolation state")
    if not git_apply(feed, combined, capture=False):
        raise ValueError("Mihomo isolation patch application failed")


if __name__ == "__main__":
    try:
        isolate(Path(sys.argv[1]), Path(__file__).resolve().parent)
    except (OSError, UnicodeError, ValueError) as exc:
        raise SystemExit("Mihomo isolation refused: " + str(exc))
