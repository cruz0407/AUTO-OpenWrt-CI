#!/usr/bin/env python3
"""Publish only this exact run's verified x86 assets; never DELETE or overwrite."""
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

TRANSIENT = {408, 429, 500, 502, 503, 504}
API = "https://api.github.com"
UPLOADS = "https://uploads.github.com"


class Refusal(Exception):
    pass


class Temporary(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHub:
    def __init__(self, repo, token, sleep=time.sleep):
        if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or
                any(p in (".", "..") for p in repo.split("/")) or not token):
            raise Refusal("missing or invalid repository authorization")
        self.repo = repo
        self.token = token
        self.sleep = sleep
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, method, path, *, payload=None, asset=None, missing_ok=False):
        # Authorization is sent only to the fixed GitHub API hosts. Never log
        # raw response bodies, URLs, arbitrary exception text or credentials.
        if method not in ("GET", "POST", "PATCH"):
            raise Refusal("unsupported API mutation")
        headers = {"Authorization": "Bearer " + self.token,
                   "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "AUTO-OpenWrt-CI-release"}
        url = (UPLOADS if asset else API) + "/repos/" + self.repo + path
        stream = None
        try:
            if asset:
                stream = asset.open("rb")
                data = stream
                headers.update({"Content-Type": "application/octet-stream",
                                "Content-Length": str(asset.stat().st_size)})
            elif payload is not None:
                data = json.dumps(payload).encode()
                headers["Content-Type"] = "application/json"
            else:
                data = None
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            with self.opener.open(req, timeout=120) as response:
                raw = response.read(16 * 1024 * 1024 + 1)
                if len(raw) > 16 * 1024 * 1024:
                    raise Refusal("GitHub response exceeded reviewed limit")
                try:
                    return json.loads(raw)
                except (UnicodeDecodeError, ValueError):
                    raise Temporary("invalid GitHub response") from None
        except urllib.error.HTTPError as e:
            if missing_ok and e.code == 404:
                return None
            if e.code in TRANSIENT:
                raise Temporary("transient GitHub HTTP " + str(e.code)) from None
            raise Refusal("GitHub HTTP " + str(e.code)) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
            raise Temporary("GitHub connection interrupted") from None
        finally:
            if stream:
                stream.close()

    def get(self, path, **kwargs):
        for attempt in range(3):
            try:
                return self.request("GET", path, **kwargs)
            except Temporary:
                if attempt == 2:
                    raise
                self.sleep(15 * (attempt + 1))

    def pages(self, path):
        # Check all visible releases for duplicate tag, not only the latest
        # page. Refuse if the bounded pagination cannot establish uniqueness.
        for page in range(1, 101):
            data = self.get(path + "?per_page=100&page=" + str(page))
            if not isinstance(data, list) or len(data) > 100 or any(not isinstance(r, dict) for r in data):
                raise Refusal("unknown GitHub list format")
            yield from data
            if len(data) < 100:
                return
        raise Refusal("GitHub list exceeded reviewed pagination limit")

    def release(self, rid):
        return self.get("/releases/" + str(rid))

    def discover(self, tag):
        matches = [r for r in self.pages("/releases") if r.get("tag_name") == tag]
        if len(matches) > 1:
            raise Refusal("multiple releases for current run tag")
        return matches[0] if matches else None

    def assets(self, rid):
        return list(self.pages("/releases/" + str(rid) + "/assets"))

    def tag_ref(self, tag):
        return self.get("/git/ref/tags/" + urllib.parse.quote(tag, safe=""), missing_ok=True)

    def create(self, tag, sha, name):
        return self.request("POST", "/releases", payload={"tag_name": tag,
            "target_commitish": sha, "name": name, "draft": True, "prerelease": False})

    def upload(self, rid, path):
        return self.request("POST", "/releases/" + str(rid) + "/assets?name=" +
                            urllib.parse.quote(path.name, safe=""), asset=path)

    def finalize(self, rid):
        # Preserve prior action's default latest behavior (no override).
        return self.request("PATCH", "/releases/" + str(rid), payload={"draft": False})


def identity(release, tag, sha, name):
    if not isinstance(release, dict) or type(release.get("id")) is not int or release["id"] <= 0:
        raise Refusal("unknown release identity")
    if (release.get("tag_name") != tag or release.get("target_commitish") != sha or
            release.get("name") != name or release.get("prerelease") is not False or
            type(release.get("draft")) is not bool or type(release.get("immutable")) is not bool):
        raise Refusal("release identity differs from current run")
    if release["draft"] and release["immutable"]:
        raise Refusal("unknown or immutable draft state")
    return release["id"]


def checked_assets(rows, expected, *, complete=False):
    present = set()
    for row in rows:
        if not isinstance(row, dict):
            raise Refusal("unknown asset metadata")
        asset = row.get("name")
        if asset not in expected or asset in present:
            raise Refusal("unexpected or duplicate release asset")
        size, digest = expected[asset]
        if (row.get("state") != "uploaded" or type(row.get("size")) is not int or row["size"] != size or
                row.get("digest") != "sha256:" + digest):
            raise Refusal("existing asset is incomplete or does not match verified bytes")
        present.add(asset)
    if complete and present != expected.keys():
        raise Refusal("release asset inventory incomplete")
    return present


def require_tag(api, tag, sha, *, required=False):
    ref = api.tag_ref(tag)
    if required:
        # A successful publish can precede visibility of the newly-created
        # ref. Retry only the read, never a tag creation/mutation.
        for _ in range(2):
            if ref is not None:
                break
            api.sleep(15)
            ref = api.tag_ref(tag)
    if ref is None:
        if required:
            raise Refusal("published tag missing")
    elif (not isinstance(ref, dict) or ref.get("ref") != "refs/tags/" + tag or
          ref.get("object", {}).get("type") != "commit" or ref["object"].get("sha") != sha):
        raise Refusal("tag does not point to current exact commit")
    return ref is not None


def publish(api, folder, expected, tag, sha, name):
    release = api.discover(tag)
    if release is None:
        if require_tag(api, tag, sha):
            raise Refusal("tag already exists without the current release")
        try:
            release = api.create(tag, sha, name)
        except Temporary:
            # A lost POST response could already have created the draft. Do
            # not repeat creation; discover the exact draft or fail closed.
            for delay in (15, 30):
                api.sleep(delay)
                release = api.discover(tag)
                if release is not None:
                    break
            if release is None:
                raise Refusal("ambiguous draft creation; preserve local assets")
    rid = identity(release, tag, sha, name)

    def fresh():
        current = api.release(rid)
        if identity(current, tag, sha, name) != rid:
            raise Refusal("release ID changed")
        return current

    def state(complete=False):
        current = fresh()
        present = checked_assets(api.assets(rid), expected, complete=complete)
        require_tag(api, tag, sha, required=not current["draft"])
        return current, present

    current, present = state()
    if not current["draft"]:
        # Idempotent read-only success for an already-complete release.
        checked_assets(api.assets(rid), expected, complete=True)
        return
    for asset in sorted(expected):
        if asset in present:
            continue
        for attempt in range(2):
            try:
                api.upload(rid, folder / asset)
            except Temporary:
                # Check for completed upload before retrying. A starter,
                # mismatch or collision is never deleted/overwritten.
                api.sleep(15)
                current, present = state()
                if not current["draft"]:
                    raise Refusal("draft unexpectedly published")
                if asset in present:
                    break
                if attempt == 1:
                    raise
            else:
                current, present = state()
                if not current["draft"] or asset not in present:
                    raise Refusal("upload not confirmed in current draft")
                break
    # Ensure an ambiguous draft creation did not race or leave duplicates.
    discovered = api.discover(tag)
    if identity(discovered, tag, sha, name) != rid:
        raise Refusal("release discovery changed")
    current, _ = state(complete=True)
    if current["draft"]:
        for attempt in range(2):
            try:
                api.finalize(rid)
            except Temporary:
                api.sleep(15)
            else:
                # If the successful API response is ahead of read visibility,
                # wait and re-read; do not repeat PATCH absent a transient.
                for _ in range(3):
                    current, _ = state(complete=True)
                    if not current["draft"]:
                        break
                    api.sleep(15)
                if current["draft"]:
                    raise Refusal("release finalization unconfirmed")
                break
            current, _ = state(complete=True)
            if not current["draft"]:
                break
            if attempt == 1:
                raise Refusal("release finalization unconfirmed")
    checked_assets(api.assets(rid), expected, complete=True)
    require_tag(api, tag, sha, required=True)
    if fresh()["draft"]:
        raise Refusal("release remains a draft")


def local_inventory(folder, platform):
    # Repeat the existing release-check on the exact local bytes; retain all
    # existing release assets and include sha256sums itself in the remote gate.
    path = Path(__file__).with_name("release-check.py")
    spec = importlib.util.spec_from_file_location("release_check", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.verify(folder, platform)
    result = {}
    for line in (folder / "sha256sums").read_text(encoding="ascii").splitlines():
        digest, name = line.split(None, 1)
        name = name.removeprefix("*")
        result[name] = ((folder / name).stat().st_size, digest)
    p = folder / "sha256sums"
    result[p.name] = (p.stat().st_size, mod.digest(p))
    return result


def prepare_recovery(folder, platform):
    expected = local_inventory(folder, platform)
    # Materialize only the validated file names, including legitimate in-tree
    # aliases, as regular files. Hard links avoid copying GBs of images.
    target = Path(tempfile.mkdtemp(prefix="x86-release-recovery-", dir=Path.cwd()))
    for name in expected:
        os.link((folder / name).resolve(strict=True), target / name)
    if local_inventory(target, platform) != expected:
        raise Refusal("recovery asset inventory changed")
    return target


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--prepare-recovery":
        platform = sys.argv[3]
        if platform not in ("lede", "immortalwrt"):
            raise Refusal("wrong recovery platform")
        target = prepare_recovery(Path(sys.argv[2]), platform)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("path=" + str(target) + "\n")
        return
    folder, platform, tag, name = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
    run = os.environ.get("GITHUB_RUN_ID", "")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    sha = os.environ.get("GITHUB_SHA", "")
    if (platform not in ("lede", "immortalwrt") or not re.fullmatch(r"[1-9][0-9]*", run)
            or not re.fullmatch(r"[1-9][0-9]*", attempt) or not re.fullmatch(r"[a-f0-9]{40}", sha)
            or not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}-\d{4}-r"+run+"-a"+attempt+"-"+platform, tag)):
        raise Refusal("release tag is not scoped to this run/attempt")
    expected = local_inventory(folder, platform)
    api = GitHub(os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GH_TOKEN", ""))
    publish(api, folder, expected, tag, sha, name)
    print("Published verified current-run release:", tag)


if __name__ == "__main__":
    try:
        main()
    except (Refusal, Temporary) as e:
        print("Release publication failed:", str(e), file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, KeyError, AttributeError, TypeError, IndexError):
        print("Release publication failed: local verification or API format error", file=sys.stderr)
        sys.exit(1)
