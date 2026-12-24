#!/usr/bin/env python3
"""Check the target image, not the Docker service used by the CI runner."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

# Container runtimes and kernel features can have other consumers. Remove
# obsolete explicit selections in our seeds; do not ban them for all users.
FORBIDDEN = {"docker", "dockerd", "docker-compose", "luci-app-docker",
             "luci-app-dockerman", "luci-lib-docker", "openclash", "luci-app-openclash"}
LANG = re.compile(r"luci-i18n-(docker|dockerman|openclash)-.+")
LUCIPKG = re.compile(r"luci-(app|theme)-[a-z0-9][a-z0-9.+-]*")
# Read metadata using the branch's native parser (handles multiline Config,
# virtual Provides and the package selected by the metadata override rules).
METADATA = r"""
parse_package_metadata("tmp/.packageinfo") or die "invalid package metadata\n";
for my $n (sort keys %package) {
    my $p = $package{$n};
    next if $p->{buildonly};
    print join("\t", $n, $p->{src}{makefile}, join(" ", @{$p->{provides}}),
               join(" ", @{$p->{depends}})), "\n";
}
"""


def forbidden(name):
    return name in FORBIDDEN or LANG.fullmatch(name) is not None


def selections(paths):
    """Read Kconfig seed overrides in order, including explicit unsets."""
    values = {}
    for path in paths:
        for line in path.read_text().splitlines():
            match = re.fullmatch(r"CONFIG_PACKAGE_(\S+)=(y|m|n)", line)
            if match:
                values[match[1]] = match[2]
            elif match := re.fullmatch(r"# CONFIG_PACKAGE_(\S+) is not set", line):
                values[match[1]] = "n"
    return values


def package_index():
    result = subprocess.run(["perl", "-I./scripts", "-Mmetadata", "-e", METADATA],
                            text=True, stdout=subprocess.PIPE, check=True)
    index, provides = {}, set()
    for line in result.stdout.splitlines():
        name, source, virtual, depends = line.split("\t")
        index[name] = (source, depends.split())
        provides.update(v.lstrip("@").split("=", 1)[0] for v in virtual.split())
    if not index:
        raise ValueError("empty tmp/.packageinfo: run make defconfig after feeds/DIY")
    return index, provides


def live_missing(index, provides, effective):
    """Only check dependencies with NO available recipe/provider. This is
    not an APK/IPK solver or ABI test. For conditional edges, evaluate the
    actual branch's packaging macro with the same normalized .config."""
    unresolved = []
    for name, (source, depends) in index.items():
        if effective.get(name) not in ("m", "y"):
            continue
        for dep in depends:
            if "@" in dep:  # Kconfig-only @FOO / +@FOO, not packages
                continue
            target = dep.rsplit(":", 1)[-1].lstrip("+")
            if target and target not in provides:
                unresolved.append((name, source, dep, target))
    if not unresolved:
        return []
    pack_mk = next((p for p in ("include/package-pack.mk", "include/package-ipkg.mk")
                    if Path(p).is_file()), None)
    if not pack_mk:
        raise ValueError("missing target packager include")
    lines = ["DUMP:=1", "empty:=", "space:=$(empty) $(empty)", "comma:=,",
             "include .config", "include " + pack_mk,
             "ifeq ($(origin filter_deps),undefined)", "$(error missing filter_deps)", "endif"]
    for i, (_, _, dep, _) in enumerate(unresolved):
        # Never interpolate executable make syntax from a metadata field.
        if not re.fullmatch(r"[A-Za-z0-9_.+:/!&|()\-]+", dep):
            raise ValueError(f"unrecognized dependency expression: {dep!r}")
        lines += [f"ifneq ($(strip $(call filter_deps,{dep})),)", f"$(info LIVE:{i})", "endif"]
    lines += [".PHONY: check", "check: ; @:"]
    result = subprocess.run(["make", "-rRs", "--no-print-directory", "-f", "-", "check"],
                            input="\n".join(lines) + "\n", text=True,
                            stdout=subprocess.PIPE, check=True)
    return [unresolved[int(s[5:])] for s in result.stdout.splitlines() if s.startswith("LIVE:")]


def check(intent, required):
    effective = selections([Path(".config")])
    if not any(v == "y" for v in effective.values()):
        raise ValueError("empty effective package selection")
    index, provides = package_index()
    errors = [f"forbidden target selection: {n}={v}" for n, v in effective.items()
              if v in ("y", "m") and forbidden(n)]
    errors += [f"required target package not selected: {n}" for n in required
               if n not in index or effective.get(n) != "y"]
    for n, v in sorted(selections(intent).items()):
        if v == "y" and LUCIPKG.fullmatch(n) and effective.get(n) != "y":
            reason = "normalized out" if n in index else "no active recipe"
            # e.g. historically absent Material3. Not a new hard requirement.
            print(f"warning: intended LuCI package {n}: {reason}", file=sys.stderr)
    for name, source, expr, target in live_missing(index, provides, effective):
        errors.append(f"{name} ({source}): missing dependency {target} [{expr}]")
    if errors:
        raise ValueError("\n".join(errors))
    print(f"preflight OK: {sum(effective.get(n) in ('y','m') for n in index)} "
          f"selected packages checked against {len(provides)} available names/providers")


def check_manifests(paths, required=()):
    for path in paths:
        names = {line.split()[0] for line in path.read_text().splitlines() if line.strip()}
        if not names:
            raise ValueError(f"empty package manifest: {path}")
        banned = sorted(n for n in names if forbidden(n))
        if banned:
            raise ValueError(f"{path}: forbidden target packages: {', '.join(banned)}")
        missing = sorted(set(required) - names)
        if missing:
            raise ValueError(f"{path}: missing required packages: {', '.join(missing)}")
        print(f"{path}: {len(names)} packages; Docker, Dockerman and OpenClash absent")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("check")
    validate.add_argument("--intent", nargs="+", required=True, type=Path)
    validate.add_argument("--require", nargs="*", default=[])
    manifest = sub.add_parser("manifest")
    manifest.add_argument("paths", nargs="+", type=Path)
    manifest.add_argument("--require", nargs="+", default=[])
    args = ap.parse_args()
    try:
        if args.command == "check":
            check(args.intent, args.require)
        else:
            check_manifests(args.paths, args.require)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"preflight failed: {exc}")
