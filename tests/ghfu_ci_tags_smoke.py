"""Retest the real GHFU controller fixture with the new unique tag form.

Metadata and all asset digests/bytes are unchanged. Only tag dates, unique
run-id/attempt components and the corresponding download URLs are synthesized.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main():
    evidence, lua = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    raw=json.loads((evidence/"releases.json").read_text())
    selected={}
    for r in raw:
        platform=r["tag_name"].rsplit("-",1)[-1]
        if platform in ("lede","immortalwrt"):
            selected.setdefault(platform,r)
    with tempfile.TemporaryDirectory() as d:
        e=Path(d)/"metadata"
        e.mkdir()
        (e.parent/"ghfu-upstream-62").symlink_to(evidence.parent/"ghfu-upstream-62",target_is_directory=True)
        for platform,r in selected.items():
            old=r["tag_name"]
            new=old.rsplit("-",1)[0]+"-r51552362762-a2-"+platform
            r["tag_name"]=new
            for key in ("html_url","tarball_url","zipball_url"):
                if key in r:
                    r[key]=r[key].replace(old,new)
            for a in r["assets"]:
                a["browser_download_url"]=a["browser_download_url"].replace(old,new)
                if a["name"] in ("sha256sums","profiles.json"):
                    shutil.copy2(evidence/f'{old}-{a["name"]}',e/f'{new}-{a["name"]}')
        (e/"releases.json").write_text(json.dumps(list(selected.values())))
        subprocess.run([sys.executable,Path(__file__).with_name("ghfu_controller_fixture.py"),e,lua],check=True)
        print("PASS: same real assets/metadata and both platform suffixes with unique run/attempt tags")


if __name__=="__main__":
    main()
