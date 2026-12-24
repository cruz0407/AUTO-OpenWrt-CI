"""Convert the publicly fetched GitHub API and two metadata fixtures into Lua.
Usage: python3 tests/ghfu_controller_fixture.py EVIDENCE /path/to/lua5.1
"""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile

evidence = Path(sys.argv[1])
lua = Path(sys.argv[2]).resolve()
repo = Path(__file__).resolve().parents[1]
upstream = evidence.parent / "ghfu-upstream-62"
# Test through the exact original controller and the actual downstream patch.
def as_lua(obj):
    if obj is None:
        return "nil"
    if isinstance(obj, bool):
        return "true" if obj else "false"
    if isinstance(obj, (int, float)):
        return str(obj)
    if isinstance(obj, str):
        # Lua 5.1 accepts decimal byte escapes, unlike JSON's \u escapes.
        return '"' + ''.join("\\%03d" % b for b in obj.encode()) + '"'
    if isinstance(obj, list):
        return "{" + ",".join(as_lua(x) for x in obj) + "}"
    return "{" + ",".join("[" + as_lua(k) + "]=" + as_lua(v) for k, v in obj.items()) + "}"

release_data = json.loads((evidence / "releases.json").read_text())
selected = {}
for r in release_data:
    platform = r["tag_name"].rsplit("-", 1)[-1]
    if platform in ("lede", "immortalwrt") and platform not in selected:
        selected[platform] = r
meta, hashes, parsed = {}, {}, {}
for release in selected.values():
    for asset in release["assets"]:
        if asset["name"] in ("sha256sums", "profiles.json"):
            p = evidence / f'{release["tag_name"]}-{asset["name"]}'
            body = p.read_bytes()
            digest = hashlib.sha256(body).hexdigest()
            assert f'sha256:{digest}' == asset["digest"]
            assert len(body) == asset["size"]
            text = body.decode()
            meta[asset["browser_download_url"]] = text
            hashes[text] = digest
            if asset["name"] == "profiles.json":
                parsed[text] = json.loads(text)
fixtures = dict(releases=selected, meta=meta, hashes=hashes, parsed=parsed)
with tempfile.TemporaryDirectory() as temp:
    t = Path(temp)
    (t / "fixture.lua").write_text("return " + as_lua(fixtures))
    original = subprocess.check_output(["git", "-C", upstream, "show",
        "1f06bd2ffc6f897a71d96543faa99767833be5f1:luci-app-ghfu/luasrc/controller/ghfu.lua"])
    (t / "original.lua").write_bytes(original)
    # Apply committed patch to a fresh checkout, not assume the modified source.
    subprocess.run(["git", "clone", "--shared", str(upstream), str(t / "upstream")], check=True)
    subprocess.run(["git", "-C", str(t / "upstream"), "apply", str(repo / "diy_part/ghfu/ghfu.patch")], check=True)
    subprocess.run([str(lua), str(repo / "tests/ghfu_controller_fixture.lua"), str(t / "fixture.lua"),
        str(t / "original.lua"), str(t / "upstream/luci-app-ghfu/luasrc/controller/ghfu.lua"),
        str(repo / "diy_part/ghfu/policy.lua")], check=True)
