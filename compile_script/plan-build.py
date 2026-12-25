#!/usr/bin/env python3
"""Resolve the complete pushed tree diff. Unknowns deliberately build both targets."""
import json
import os
import re
import subprocess

PLATFORMS = ("lede", "immortalwrt")


def platform(name):
    lede = name == "lede"
    return {"platform": name, "config_name": "x86_64", "value": {
        "PLATFORM": name,
        "REPO_URL": "https://github.com/" + ("coolsnowwolf/lede" if lede else "immortalwrt/immortalwrt"),
        "REPO_BRANCH": "master" if lede else "openwrt-25.12",
        "CONFIG_FILE": f"configs/x86_64-{name}.config", "CONFIG_NAME": "x86_64",
        **{f"DIY_P{i}": f"diy_part/{name}_diy/diy-part{i}.sh" for i in (1, 2, 3)},
        "DEPENDENCE": f"diy_part/{name}_dependence", "SEED_CONFIG": f"configs/seed/{name}_seed.config",
        "RELEASE_PREFIX": "LEDE" if lede else "ImmortalWrt"}}


def affected(path):
    # Only these known non-inputs are docs. A markdown file under files/ or a recipe
    # may ship in the image; do not glob-ignore Markdown across the repository.
    if path in ("README.md", "README-en.md", "configs/seed/seed.md", "docs/ci-cache.md"):
        return ()
    if path.startswith("devices/r66s/") or path == ".github/workflows/build-r66s.yml":
        return ()
    for p in PLATFORMS:
        v = platform(p)["value"]
        if path in (v["CONFIG_FILE"], v["SEED_CONFIG"], v["DEPENDENCE"]) or path.startswith(f"diy_part/{p}_diy/"):
            return (p,)
    return PLATFORMS


def plan(event, before, after):
    if event != "push":
        return list(PLATFORMS), "full event"
    if not all(re.fullmatch(r"[0-9a-f]{40}", s) and s != "0"*40 for s in (before, after)):
        return list(PLATFORMS), "missing/first push endpoints"
    try:
        subprocess.run(["git", "merge-base", "--is-ancestor", before, after], check=True)
        # --no-renames emits old and new paths for all renames, including cross-platform.
        paths = subprocess.check_output(["git", "diff", "--name-only", "--no-renames", "-z", before, after, "--"])
    except (OSError, subprocess.CalledProcessError):
        return list(PLATFORMS), "incomplete or non-fast-forward diff"
    targets = {p for raw in paths.split(b"\0") if raw for p in affected(os.fsdecode(raw))}
    return [p for p in PLATFORMS if p in targets], "complete before..after diff"


if __name__ == "__main__":
    targets, reason = plan(os.getenv("GITHUB_EVENT_NAME", ""), os.getenv("PUSH_BEFORE", ""), os.getenv("GITHUB_SHA", ""))
    matrix = json.dumps({"include": [platform(p) for p in targets]}, separators=(",", ":"))
    result = "matrix=" + matrix + "\nhas_work=" + ("true" if targets else "false")
    print(f"{reason}: {', '.join(targets) or 'no firmware changes'}")
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print(result, file=out)
    else:
        print(result)
