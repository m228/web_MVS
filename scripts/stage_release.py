"""Prepare and verify matching draft releases from the existing MaxVision build output."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
import zipfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


CHUNK = 1024 * 1024
PRIVATE_FILES = {"enroll_key.txt", "server.json", "writer.token", "writer.password", ".git-credentials"}


def numeric_version(tag):
    if not re.fullmatch(r"v\d+(?:\.\d+){1,3}", tag):
        raise ValueError(f"Invalid MaxVision release tag: {tag}")
    return tuple(map(int, tag[1:].split(".")))


def digest(stream):
    checksum = hashlib.sha256()
    for data in iter(lambda: stream.read(CHUNK), b""):
        checksum.update(data)
    return checksum.hexdigest()


def origin(url):
    parsed = urlsplit(url)
    return parsed.scheme, parsed.hostname, parsed.port


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected and origin(req.full_url) != origin(newurl):
            if urlsplit(newurl).scheme != "https":
                raise ValueError("Insecure download redirect")
            redirected.remove_header("Authorization")
        return redirected


def multipart(path, boundary):
    header = (f'--{boundary}\r\nContent-Disposition: form-data; name="attachment"; '
              f'filename="{path.name}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
    end = f"\r\n--{boundary}--\r\n".encode()

    def parts():
        yield header
        with path.open("rb") as stream:
            yield from iter(lambda: stream.read(CHUNK), b"")
        yield end

    return parts(), len(header) + path.stat().st_size + len(end)


class Forge:
    def __init__(self, base, repo, token, github=False, ssh_tunnel=False):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            raise ValueError("Invalid repository name")
        parts = urlsplit(base)
        if ssh_tunnel and (github or parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port):
            raise ValueError("SSH tunnel requires a pinned forward to a numeric loopback address")
        if ((parts.scheme != "https" and not ssh_tunnel) or not parts.hostname or parts.username
                or parts.password or parts.query or parts.fragment):
            raise ValueError("Expected HTTPS forge URL")
        self.github = github
        self.result = "not verified"
        self.public = None
        self.label = "GitHub" if github else "Gitea"
        self.api = f"{base.rstrip('/')}/repos/{repo}"
        self.upload_api = f"https://uploads.github.com/repos/{repo}" if github else self.api
        self.push_url = f"https://github.com/{repo}.git" if github else None
        self.token = token
        self.web_base = base.rstrip("/").removesuffix("/api/v1")
        self.opener = build_opener(ProxyHandler({}), SafeRedirect()) if ssh_tunnel else build_opener(SafeRedirect())

    def request(self, url, method="GET", body=None, headers=None):
        if origin(url) not in (origin(self.api), origin(self.upload_api)):
            raise ValueError("Unexpected authenticated URL")
        request = Request(url, data=body, method=method, headers={
            "Authorization": ("Bearer " if self.github else "token ") + self.token,
            "User-Agent": "MaxVision-release", **(headers or {})})
        return self.opener.open(request, timeout=180)

    def pages(self, path):
        size_key = "per_page" if self.github else "limit"
        page = 1
        while True:
            with self.request(f"{self.api}/{path}?{size_key}=50&page={page}") as reply:
                rows = json.load(reply)
            if not rows:
                return
            yield from rows
            page += 1

    def verify_public(self, tag, files):
        if not self.public:
            return
        # Probe the same anonymous URLs used by clients, never send a writer token.
        metadata, downloads = self.public
        opener = build_opener(SafeRedirect())
        with opener.open(metadata + "/latest", timeout=30) as reply:
            latest = json.load(reply)
        rows = {r["name"]: r for r in latest["assets"]}
        if (latest["tag_name"] != tag or latest.get("draft") or latest.get("prerelease")
                or len(rows) != len(latest["assets"]) or rows.keys() != files.keys()):
            raise ValueError(f"{self.label}: public Latest or attachment list mismatch")
        for name, (_, size, sha) in files.items():
            row = rows[name]
            if row["size"] != size or (name != "SHA256SUMS" and row.get("digest") != "sha256:" + sha):
                raise ValueError(f"{self.label}: invalid public metadata for {name}")
            url = f"{downloads}/{tag}/{name}"
            if name.endswith(".zip"):
                probe = Request(url, headers={"Range": "bytes=0-0"})
                with opener.open(probe, timeout=30) as reply:
                    if (reply.status != 206 or reply.headers.get("Content-Range") != f"bytes 0-0/{size}"
                            or len(reply.read(2)) != 1):
                        raise ValueError(f"{self.label}: Range unavailable for {name}")
            with opener.open(url, timeout=180) as reply:
                if reply.status != 200 or digest(reply) != sha:
                    raise ValueError(f"{self.label}: public SHA-256 mismatch for {name}")
            print(f"{self.label}: download OK {name} sha256:{sha}", flush=True)

    def release(self, tag):
        return next((row for row in self.pages("releases") if row["tag_name"] == tag), None)

    def release_latest(self):
        try:
            return self.get("releases/latest")
        except HTTPError as exc:
            if exc.code != 404:
                raise
            return None

    def get(self, path):
        with self.request(self.api + "/" + path) as reply:
            return json.load(reply)

    def main_sha(self):
        return self.get("branches/main")["commit"]["sha" if self.github else "id"]

    def check_refs(self, tag, revision, require_tag=False, recovery=False):
        if not recovery and self.main_sha() != revision:
            raise ValueError(f"{self.label}: main differs from build commit")
        encoded = quote(tag, safe="")
        try:
            if self.github:
                obj = self.get("git/ref/tags/" + encoded)["object"]
            else:
                tag_sha = self.get("tags/" + encoded)["commit"]["sha"]
        except HTTPError as exc:
            if exc.code == 404 and not require_tag:
                return
            raise
        if self.github:
            while obj["type"] == "tag":
                obj = self.get("git/tags/" + obj["sha"])["object"]
            tag_sha = obj["sha"] if obj["type"] == "commit" else None
        if tag_sha != revision:
            raise ValueError(f"{self.label}: {tag} points to a different commit")

    def published(self, tag):
        # A carried component always points at a public release. Avoid paging through years of drafts.
        try:
            return self.get("releases/tags/" + quote(tag, safe=""))
        except HTTPError as exc:
            if exc.code != 404:
                raise
            return None

    def draft(self, tag, rev, notes):
        data = {"tag_name": tag, "name": tag, "target_commitish": rev, "draft": True, "body": notes}
        with self.request(self.api + "/releases", "POST", json.dumps(data).encode(),
                          {"Content-Type": "application/json"}) as reply:
            return json.load(reply)

    def publish(self, release):
        with self.request(f"{self.api}/releases/{release['id']}", "PATCH", b'{"draft":false}',
                          {"Content-Type": "application/json"}) as reply:
            if json.load(reply)["draft"] is not False:
                raise ValueError(f"{self.label}: publication not confirmed")

    def remove_starter(self, row):
        # GitHub documents status "starter" for an empty interrupted upload. Only our matching draft reaches here.
        with self.request(f"{self.api}/releases/assets/{row['id']}", "DELETE"):
            pass

    def assets(self, release):
        path = f"releases/{release['id']}/assets"
        # Gitea 1.24 GetReleaseAttachments returns the complete list and ignores page.
        entries = self.pages(path) if self.github else self.get(path)
        assets = {}
        for row in entries:
            if row["name"] in assets:
                raise ValueError(f"{self.label}: duplicate asset {row['name']}")
            assets[row["name"]] = row
        return assets

    def upload(self, release, path):
        url = f"{self.upload_api}/releases/{release['id']}/assets?" + urlencode({"name": path.name})
        with path.open("rb") as stream:
            body, size, mimetype = stream, path.stat().st_size, "application/octet-stream"
            if not self.github:
                boundary = uuid.uuid4().hex
                body, size = multipart(path, boundary)
                mimetype = "multipart/form-data; boundary=" + boundary
            with self.request(url, "POST", body, {"Content-Type": mimetype, "Content-Length": str(size)}) as reply:
                return json.load(reply)

    def checksum(self, row):
        declared = row.get("digest", "")
        if declared and re.fullmatch("sha256:[0-9a-f]{64}", declared):
            return declared[7:]
        if self.github:
            url = f"{self.api}/releases/assets/{row['id']}"
        else:
            # ROOT_URL may name an interactive gateway. Fetch by UUID through the configured trusted transport.
            url = self.web_base + "/attachments/" + str(uuid.UUID(row["uuid"]))
        with self.request(url, headers={"Accept": "application/octet-stream"}) as reply:
            return digest(reply)


def read_build(root):
    dist = root / "dist"
    manifest = json.loads((dist / "components.json").read_text(encoding="utf-8-sig"))
    tag = "v" + (root / "RELEASE").read_text(encoding="utf-8-sig").strip()
    if "v" + manifest["release"] != tag:
        raise ValueError("Manifest / RELEASE mismatch")
    files = {}
    for line in (dist / "release_files.txt").read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        path = (root / line.strip().replace("\\", "/")).resolve(strict=True)
        if (path.parent != dist.resolve() or not re.fullmatch(r"[a-zA-Z0-9_.-]+", path.name)
                or path.name in files or not path.is_file()):
            raise ValueError(f"Invalid asset path in release_files.txt: {path.name}")
        if path.suffix.casefold() == ".zip":
            with zipfile.ZipFile(path) as archive:
                for entry in archive.infolist():
                    if entry.filename.replace("\\", "/").rsplit("/", 1)[-1].casefold() in PRIVATE_FILES:
                        raise ValueError(f"Private configuration in {path.name}: {entry.filename}")
        with path.open("rb") as stream:
            files[path.name] = (path, path.stat().st_size, digest(stream))
    components = manifest["components"]
    expected = {"components.json"} | {c["asset"] for c in components.values() if c["tag"] == tag}
    if expected != files.keys() or "main" not in components:
        raise ValueError("Manifest and release_files.txt describe different assets")
    return tag, files, components, (dist / "release_notes.txt").read_text(encoding="utf-8-sig")


def stage(forges, build, revision, publish_tag=None, dry=False, repo_root=None, recover=False):
    tag, files, components, notes = build
    if dry and publish_tag:
        raise ValueError("Dry run cannot publish")
    if publish_tag is not None and publish_tag != tag:
        raise ValueError("Explicit publication tag differs from RELEASE")
    # One deterministic checksum list per tag. Older component references retain their own release's list.
    with tempfile.TemporaryDirectory(prefix="maxvision-checksums-") as work:
        files = files.copy()
        main_zip = components["main"]["asset"]
        if main_zip in files:
            sidecar = Path(work) / (main_zip + ".files.sha256")
            names = set()
            with zipfile.ZipFile(files[main_zip][0]) as bundle, sidecar.open("w", encoding="utf-8", newline="\n") as out:
                for entry in bundle.infolist():
                    if entry.is_dir():
                        continue
                    if entry.filename in names or "\r" in entry.filename or "\n" in entry.filename:
                        raise ValueError(f"Ambiguous file name in {main_zip}")
                    names.add(entry.filename)
                    with bundle.open(entry) as stream:
                        out.write(f"{digest(stream)}  {entry.filename}\n")
            with sidecar.open("rb") as stream:
                files[sidecar.name] = (sidecar, sidecar.stat().st_size, digest(stream))
            if sidecar.stat().st_size > 2_000_000 or not names:
                raise ValueError(f"{sidecar.name} is empty or exceeds the supported client metadata size")
        sums = Path(work) / "SHA256SUMS"
        data = "".join(f"{files[name][2]}  {name}\n" for name in sorted(files)).encode("ascii")
        sums.write_bytes(data)
        files = {**files, sums.name: (sums, len(data), hashlib.sha256(data).hexdigest())}
        _stage(forges, tag, files, components, notes, revision, publish_tag, dry, repo_root, recover)


def _stage(forges, tag, files, components, notes, revision, publish_tag, dry, repo_root, recover):
    existing = {forge: forge.release(tag) for forge in forges}
    recovery = any(r and not r["draft"] for r in existing.values())
    if recover and not recovery:
        raise ValueError("Recovery requires an already published copy at this exact tag")
    sync = None
    for forge, release in existing.items():
        if recovery and (not release or release["target_commitish"] != revision):
            raise ValueError(f"{forge.label}: missing original matching release for recovery")
        latest = forge.release_latest()
        if latest and latest["tag_name"] != tag and numeric_version(latest["tag_name"]) > numeric_version(tag):
            raise ValueError(f"{forge.label}: newer latest release, refusing to promote an old tag")
        if not recovery and forge.github and repo_root:
            head = forge.main_sha()
            if head != revision:
                ancestry = subprocess.run(["git", "-C", str(repo_root), "merge-base", "--is-ancestor", head, revision],
                                          capture_output=True)
                if ancestry.returncode:
                    raise ValueError(f"GitHub main {head} is not a confirmed ancestor of {revision}; cannot fast-forward")
                sync = forge
                print(f"GitHub main requires fast-forward {head} -> {revision} from Gitea main")
        # A pending fast-forward has already checked the GitHub head; a conflicting tag still blocks it.
        forge.check_refs(tag, revision, require_tag=bool(release and not release["draft"]), recovery=recovery or forge is sync)
    for old_tag, name in sorted({(c["tag"], c["asset"]) for c in components.values() if c["tag"] != tag}):
        checksums = set()
        for forge in forges:
            old = forge.published(old_tag)
            if not old or old["tag_name"] != old_tag or old["draft"] or old.get("prerelease"):
                raise ValueError(f"{forge.label}: missing published {old_tag}")
            row = forge.assets(old).get(name)
            if not row:
                raise ValueError(f"{forge.label}: missing {old_tag}/{name}")
            checksums.add(forge.checksum(row))
        if len(checksums) != 1:
            raise ValueError(f"Carried asset differs: {old_tag}/{name}")
    if sync and not dry:
        if not publish_tag:
            raise ValueError("GitHub main needs a fast-forward. Confirm publication with release.bat.")
        if next(f for f in forges if not f.github).main_sha() != revision:
            raise ValueError("Gitea main moved during preflight")
        # Git's ordinary receive-pack checks the actual remote ref at push time. No forced updates/deletions.
        subprocess.run(["git", "-C", str(repo_root), "-c", "credential.helper=",
                        "-c", "credential.helper=!gh auth git-credential", "push",
                        sync.push_url, revision + ":refs/heads/main"], check=True, timeout=180)
        sync.check_refs(tag, revision)
        if next(f for f in forges if not f.github).main_sha() != revision:
            raise ValueError("Gitea main moved during GitHub synchronization")
    verified = []
    for forge in forges:
        release = existing[forge]
        if not release and dry:
            forge.result = f"ready for new draft {tag}"
            print(f"{forge.label}: {forge.result}")
            continue
        release = release or forge.draft(tag, revision, notes)
        if (release["target_commitish"] != revision or release.get("prerelease", False) or
                release["name"] != tag or release["body"].replace("\r\n", "\n") != notes.replace("\r\n", "\n")):
            raise ValueError(f"{forge.label}: incompatible existing release {tag}")
        rows = forge.assets(release)
        if rows.keys() - files.keys():
            raise ValueError(f"{forge.label}: unexpected assets in {tag}")
        if not release["draft"]:
            if files.keys() != rows.keys():
                raise ValueError(f"{forge.label}: incomplete already published release")
        for name, (path, _, _) in files.items():
            row = rows.get(name)
            if (not dry and release["draft"] and forge.github and row
                    and row.get("state") == "starter" and row["size"] == 0):
                forge.remove_starter(row)
                del rows[name]
            if name not in rows and not dry:
                forge.upload(release, path)
        if not dry:
            rows = forge.assets(release)
        if not dry and rows.keys() != files.keys():
            raise ValueError(f"{forge.label}: draft has the wrong asset set")
        for name, (_, size, checksum) in files.items():
            if dry and name not in rows:
                continue
            row = rows[name]
            if dry and forge.github and release["draft"] and row.get("state") == "starter" and row["size"] == 0:
                continue
            if row["size"] != size or forge.checksum(row) != checksum:
                raise ValueError(f"{forge.label}: {tag}/{name} checksum or size mismatch")
        forge.result = f"verified {'draft' if release['draft'] else 'published'} {tag} ({len(rows)} assets)"
        print(f"{forge.label}: {forge.result}", flush=True)
        verified.append((forge, release))
    if publish_tag:
        # Complete the fallback copy before primary clients can discover the release.
        for forge, release in sorted(verified, key=lambda pair: not pair[0].github):
            forge.check_refs(tag, revision, require_tag=not release["draft"], recovery=recovery)
            if release["draft"]:
                forge.result = f"{tag} publication attempted, confirmation pending"
                forge.publish(release)
                forge.check_refs(tag, revision, require_tag=True, recovery=recovery)
                print(f"{forge.label}: published {tag}")
            forge.result = f"published {tag}, Latest verification pending"
            latest = forge.release_latest()
            if not latest or latest["tag_name"] != tag:
                raise ValueError(f"{forge.label}: published tag has not appeared as latest")
            forge.result = f"published {tag}, Latest OK, download verification pending"
            forge.verify_public(tag, files)
            forge.result = f"published {tag}, Latest and SHA-256 OK"


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True, encoding="utf-8").strip()


def source_state(root):
    if git(root, "status", "--porcelain"):
        raise ValueError("Build and release require a clean checkout")
    return {"commit": git(root, "rev-parse", "HEAD"), "tree": git(root, "rev-parse", "HEAD^{tree}")}


def build_fingerprint(build):
    tag, files, _, notes = build
    return {"tag": tag, "assets": {name: checksum for name, (_, _, checksum) in files.items()},
            "notes_sha256": hashlib.sha256(notes.encode("utf-8")).hexdigest()}


def record_build(root, begin):
    dist = root / "dist"
    started, receipt = dist / "build-start.json", dist / "build-receipt.json"
    if begin:
        # A failed or interrupted build must leave its predecessor unpublishable.
        receipt.unlink(missing_ok=True)
        started.unlink(missing_ok=True)
        started.write_text(json.dumps(source_state(root)), encoding="utf-8")
        return
    snapshot = json.loads(started.read_text(encoding="utf-8"))
    if snapshot != source_state(root):
        raise ValueError("Sources changed during the build")
    package = read_build(root)
    if any(p.stat().st_mtime_ns < started.stat().st_mtime_ns for p, _, _ in package[1].values()):
        raise ValueError("Stale release file predates the current build")
    record = {**snapshot, **build_fingerprint(package)}
    temp = dist / "build-receipt.json.tmp"
    temp.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
    os.replace(temp, receipt)
    started.unlink()


def verified_build(root, recover=False):
    branch = git(root, "branch", "--show-current")
    if branch != "main" and not (recover and not branch):
        raise ValueError("Release requires clean main checkout")
    state = source_state(root)
    receipt = root / "dist/build-receipt.json"
    if not receipt.is_file():
        raise ValueError("Release build receipt missing. Run build.bat in a clean checkout.")
    record = json.loads(receipt.read_text(encoding="utf-8"))
    commit = record.get("commit", "")
    if (not re.fullmatch(r"[a-f0-9]{40}", commit) or state["tree"] != record.get("tree")
            or git(root, "rev-parse", commit + "^{tree}") != state["tree"]):
        raise ValueError("Current source tree differs from the original build. To finish a partial release, create a "
                         "clean detached checkout at the already published tag commit, copy the original dist "
                         "including build-receipt.json into it, and run release.bat recover <exact-tag>.")
    build = read_build(root)
    if any(record.get(key) != value for key, value in build_fingerprint(build).items()):
        raise ValueError("Build outputs or notes differ from the build receipt")
    return build, state["commit"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_root", type=Path)
    parser.add_argument("--github-repo", default="m228/web_MVS")
    parser.add_argument("--gitea-repo", default="lab-admin/web_MVS")
    parser.add_argument("--gitea-api", default=os.environ.get("MV_GITEA_API"))
    parser.add_argument("--ssh-tunnel", action="store_true", help="use an established SSH loopback forward to Gitea")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--begin-build", action="store_true")
    modes.add_argument("--finish-build", action="store_true")
    modes.add_argument("--dry", action="store_true", help="verify remote refs and carried components without writes")
    modes.add_argument("--stage", action="store_true", help="create and verify draft copies")
    modes.add_argument("--publish-tag", help="verify both copies and publish this exact tag")
    modes.add_argument("--recover-tag", help="complete a partially published exact tag from the original clean detached checkout")
    args = parser.parse_args()
    root = args.build_root.resolve()
    if args.begin_build or args.finish_build:
        record_build(root, args.begin_build)
        raise SystemExit(0)
    build, revision = verified_build(root, recover=bool(args.recover_tag))
    print(f"{build[0]} at {revision}, local assets {len(build[1])}")
    if args.stage or args.publish_tag or args.recover_tag or args.dry:
        gh_token = os.environ.get("GH_TOKEN") or subprocess.check_output(
            ["gh", "auth", "token", "--hostname", "github.com"], text=True).strip()
        from publisher_access import gitea_endpoint, writer_token
        with gitea_endpoint(args.gitea_api, args.ssh_tunnel) as (api_url, tunnel):
            primary = Forge(api_url, args.gitea_repo, writer_token(), ssh_tunnel=tunnel)
            reserve = Forge("https://api.github.com", args.github_repo, gh_token, github=True)
            if args.gitea_repo == "lab-admin/web_MVS":
                gateway = "https://176.108.253.66/updates"
                primary.public = (gateway + "/releases", gateway + "/assets")
            reserve.public = (reserve.api + "/releases", f"https://github.com/{args.github_repo}/releases/download")
            try:
                stage([primary, reserve], build, revision, args.publish_tag or args.recover_tag,
                      dry=args.dry, repo_root=root, recover=bool(args.recover_tag))
            finally:
                for forge in (primary, reserve):
                    print(f"[release] {forge.label}: {forge.result}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[release] STOP: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
