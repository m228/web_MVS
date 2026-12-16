import contextlib
import hashlib
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
import zipfile
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

if Path(__file__).parent.name == "tests":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build_tools" / "scripts"))
from stage_release import Forge, read_build, record_build, stage, verified_build


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, code=200):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        parts = urlsplit(self.path)
        forge, route = parts.path.strip("/").split("/", 1)
        return forge, route.split("/"), parse_qs(parts.query)

    def do_GET(self):
        forge, path, query = self.route()
        releases = self.server.releases[forge]
        if path == ["branches", "main"]:
            return self.reply({"commit": {"sha" if forge == "github" else "id": self.server.main[forge]}})
        if path[0] == "tags" or path[:3] == ["git", "ref", "tags"]:
            key = path[-1]
            sha = self.server.tags[forge].get(key)
            if not sha:
                return self.reply({}, 404)
            return self.reply({"object": {"type": "commit", "sha": sha}} if forge == "github" else {"commit": {"sha": sha}})
        if path[:2] == ["releases", "tags"]:
            old = next((r for r in releases.values() if r["tag_name"] == path[-1]), None)
            return self.reply(old or {}, 200 if old else 404)
        if path == ["releases", "latest"]:
            latest = next((r for r in reversed(list(releases.values())) if not r["draft"]), None)
            return self.reply(latest or {}, 200 if latest else 404)
        if path == ["releases"]:
            return self.reply(list(releases.values()) if query["page"] == ["1"] else [])
        if path[0] == "attachments":
            return self.reply(self.server.data[forge][uuid.UUID(path[-1]).int])
        if path[:2] == ["releases", "assets"]:
            return self.reply(self.server.data[forge][int(path[-1])])
        if forge == "gitea":
            assert not query
            return self.reply(releases[int(path[1])]["assets"])
        return self.reply(releases[int(path[1])]["assets"] if query["page"] == ["1"] else [])

    def do_POST(self):
        forge, path, query = self.route()
        releases = self.server.releases[forge]
        data = self.rfile.read(int(self.headers["Content-Length"]))
        if path == ["releases"]:
            row = dict(json.loads(data), id=len(releases) + 1, assets=[])
            releases[row["id"]] = row
            return self.reply(row, 201)
        if self.server.fail == forge:
            return self.reply({}, 503)
        name = query["name"][0]
        if forge == "gitea":
            message = BytesParser(policy=policy.default).parsebytes(
                ("Content-Type: " + self.headers["Content-Type"] + "\r\n\r\n").encode() + data)
            part, = message.iter_parts()
            assert part.get_filename() == name
            assert part.get_param("name", header="Content-Disposition") == "attachment"
            data = part.get_payload(decode=True)
        ident = max(self.server.data[forge], default=0) + 1
        url = f"http://127.0.0.1:{self.server.server_port}/{forge}/download/{ident}"
        asset = dict(id=ident, size=len(data), name=name, uuid=str(uuid.UUID(int=ident)), browser_download_url=url)
        releases[int(path[1])]["assets"].append(asset)
        self.server.data[forge][ident] = data
        self.server.uploads += 1
        return self.reply(asset, 201)

    def do_DELETE(self):
        forge, path, _ = self.route()
        assert forge == "github" and path[:2] == ["releases", "assets"]
        rows = self.server.releases[forge][1]["assets"]
        row = next(r for r in rows if r["id"] == int(path[-1]))
        assert row["state"] == "starter"
        rows.remove(row)
        return self.reply(b"", 204)

    def do_PATCH(self):
        forge, path, _ = self.route()
        assert json.loads(self.rfile.read(int(self.headers["Content-Length"]))) == {"draft": False}
        if self.server.fail_publish == forge:
            return self.reply({}, 503)
        release = self.server.releases[forge][int(path[1])]
        release["draft"] = False
        self.server.tags[forge][release["tag_name"]] = release["target_commitish"]
        self.server.publications.append(forge)
        return self.reply(release)


class PublisherTest(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        dist = root / "dist"
        dist.mkdir()
        (root / "RELEASE").write_text("1.0")
        (dist / "release_notes.txt").write_text("build 1")
        with zipfile.ZipFile(dist / "web_MVS_v1.zip", "w") as archive:
            archive.writestr("test/с пробелом.txt", b"fixture" * 200000)
        self.manifest = {"release": "1.0", "components": {"main": {"tag": "v1.0", "asset": "web_MVS_v1.zip"}}}
        (dist / "components.json").write_text(json.dumps(self.manifest))
        (dist / "release_files.txt").write_text("dist\\web_MVS_v1.zip\ndist\\components.json\n")
        self.root = root
        self.server = self.stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), API))
        self.server.releases = {"gitea": {}, "github": {}}
        self.server.data = {"gitea": {}, "github": {}}
        self.server.fail = None
        self.server.fail_publish = None
        self.server.publications = []
        self.server.main = {name: "a" * 40 for name in self.server.data}
        self.server.tags = {name: {} for name in self.server.data}
        self.server.uploads = 0
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.stack.callback(self.server.shutdown)
        self.forges = []
        for name in self.server.data:
            forge = Forge("https://example.invalid", "team/app", "test", github=name == "github")
            forge.api = forge.upload_api = forge.web_base = f"http://127.0.0.1:{self.server.server_port}/{name}"
            self.forges.append(forge)

    def stage(self, publish_tag=None):
        stage(self.forges, read_build(self.root), "a" * 40, publish_tag)

    def test_interrupted_and_repeated_upload(self):
        self.server.fail = "github"
        with self.assertRaises(HTTPError):
            self.stage()
        self.assertEqual(self.server.uploads, 4)
        self.server.fail = None
        self.stage()
        self.stage()
        self.assertEqual(self.server.uploads, 8)
        self.assertEqual(self.server.data["gitea"], self.server.data["github"])
        self.assertTrue(all(releases[1]["draft"] for releases in self.server.releases.values()))
        entries = self.server.releases["gitea"][1]["assets"]
        contents = {r["name"]: self.server.data["gitea"][r["id"]] for r in entries}
        expected = "".join(f"{hashlib.sha256(contents[name]).hexdigest()}  {name}\n"
                           for name in ["components.json", "web_MVS_v1.zip", "web_MVS_v1.zip.files.sha256"])
        self.assertEqual(contents["SHA256SUMS"], expected.encode())
        entry_hash = hashlib.sha256(b"fixture" * 200000).hexdigest()
        self.assertEqual(contents["web_MVS_v1.zip.files.sha256"], f"{entry_hash}  test/с пробелом.txt\n".encode())

    def test_dry_is_readonly_and_repairs_only_draft_starter_on_retry(self):
        stage(self.forges, read_build(self.root), "a" * 40, dry=True)
        self.assertFalse(any(self.server.releases.values()))
        self.stage()
        self.server.releases["github"][1]["assets"][0].update(state="starter", size=0)
        stage(self.forges, read_build(self.root), "a" * 40, dry=True)
        self.assertEqual(self.server.uploads, 8)
        self.stage()
        self.assertEqual(self.server.uploads, 9)

    def test_existing_asset_modified(self):
        self.stage()
        self.server.data["gitea"][1] = b"x" * len(self.server.data["gitea"][1])
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.stage()
        self.assertEqual(self.server.uploads, 8)

    def test_carried_service_required_on_both(self):
        self.manifest["components"]["motion"] = {"tag": "v0.0", "asset": "motion.zip"}
        (self.root / "dist/components.json").write_text(json.dumps(self.manifest))
        for forge in self.forges:
            old = forge.draft("v0.0", "a" * 40, "")
            self.server.releases[forge.label.lower()][old["id"]]["draft"] = False
            path = self.root / "motion.zip"
            path.write_bytes(b"previous")
            if not forge.github:
                forge.upload(old, path)
        with self.assertRaisesRegex(ValueError, "GitHub: missing v0.0/motion.zip"):
            self.stage()
        self.assertEqual(len(self.server.releases["gitea"]), 1)
        self.forges[1].upload(self.forges[1].release("v0.0"), path)
        self.stage()
        self.assertEqual(self.server.uploads, 10)

    def test_published_release_immutable(self):
        self.stage()
        self.server.releases["gitea"][1]["draft"] = False
        self.server.tags["gitea"]["v1.0"] = "a" * 40
        self.server.releases["gitea"][1]["assets"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete already published"):
            self.stage()
        self.assertEqual(self.server.uploads, 8)

    def test_wrong_release(self):
        (self.root / "RELEASE").write_text("2")
        with self.assertRaisesRegex(ValueError, "mismatch"):
            self.stage()
        self.assertEqual(self.server.uploads, 0)

    def test_build_receipt_binds_outputs_and_source_tree(self):
        git = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        def run(*args):
            subprocess.run(git + list(args), cwd=self.root, capture_output=True, check=True)
        run("init", "-q", "-b", "main")
        (self.root / ".gitignore").write_text("dist/\n")
        run("add", ".")
        run("commit", "-qm", "fixture")
        record_build(self.root, True)
        for path, _, _ in read_build(self.root)[1].values():
            path.touch()
        record_build(self.root, False)
        _, before = verified_build(self.root)
        run("commit", "--allow-empty", "-qm", "same tree merge equivalent")
        _, after = verified_build(self.root)
        self.assertNotEqual(before, after)
        (self.root / "dist/release_notes.txt").write_text("different notes")
        with self.assertRaisesRegex(ValueError, "differ from the build receipt"):
            verified_build(self.root)
        (self.root / "README.md").write_text("different tree\n")
        run("add", ".")
        run("commit", "-qm", "different tree")
        with self.assertRaisesRegex(ValueError, "differs from the original build"):
            verified_build(self.root)

    def test_zip_with_private_configuration_is_rejected(self):
        with zipfile.ZipFile(self.root / "dist/web_MVS_v1.zip", "a") as archive:
            archive.writestr("_internal/ENROLL_KEY.txt", b"fixture")
        with self.assertRaisesRegex(ValueError, "Private configuration"):
            read_build(self.root)

    def test_newer_latest_prevents_any_draft(self):
        self.server.releases["github"][1] = {"tag_name": "v3.0.108", "draft": False}
        _, files, components, notes = read_build(self.root)
        with self.assertRaisesRegex(ValueError, "newer latest"):
            stage(self.forges, ("v3.0.106", files, components, notes), "a"*40, "v3.0.106")
        self.assertFalse(self.server.releases["gitea"])
        self.assertEqual(self.server.uploads, 0)

    def test_failed_public_check_resumes_without_republishing(self):
        from unittest.mock import patch
        github = self.forges[1]
        with patch.object(github, "verify_public", side_effect=ValueError("gateway unavailable")):
            with self.assertRaisesRegex(ValueError, "gateway unavailable"):
                self.stage("v1.0")
        self.assertIn("verification pending", github.result)
        self.assertEqual(self.server.publications, ["github"])
        self.stage("v1.0")
        self.assertEqual(self.server.publications, ["github", "gitea"])
        self.assertEqual(self.server.uploads, 8)

    def test_client_download_check_rejects_bad_metadata_and_bytes(self):
        import io
        from unittest.mock import patch
        payload = b"manifest"
        name = "components.json"
        sha = hashlib.sha256(payload).hexdigest()
        files = {name: (None, len(payload), sha)}
        forge = self.forges[0]
        forge.public = ("https://fixture/releases", "https://fixture/assets")
        latest = {"tag_name": "v1.0", "assets": [{"name": name, "size": len(payload), "digest": "sha256:" + sha}]}
        with patch("stage_release.build_opener") as create:
            def responses(data):
                stream = io.BytesIO(data)
                stream.status = 200
                create.return_value.open.side_effect = [io.BytesIO(json.dumps(latest).encode()), stream]
            responses(payload)
            forge.verify_public("v1.0", files)
            responses(b"damaged!")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                forge.verify_public("v1.0", files)
            latest["assets"][0]["digest"] = None
            responses(payload)
            with self.assertRaisesRegex(ValueError, "metadata"):
                forge.verify_public("v1.0", files)

    def test_partial_publication_resumes(self):
        self.server.fail_publish = "gitea"
        with self.assertRaises(HTTPError):
            self.stage("v1.0")
        self.assertEqual(self.server.publications, ["github"])
        self.server.fail_publish = None
        self.server.main.update(gitea="b"*40, github="b"*40)
        self.stage("v1.0")
        self.stage("v1.0")
        self.assertEqual(self.server.publications, ["github", "gitea"])
        self.assertEqual(self.server.uploads, 8)

    def test_wrong_ref_prevents_staging(self):
        self.server.main["github"] = "b" * 40
        with self.assertRaisesRegex(ValueError, "main differs"):
            self.stage()
        self.server.main["github"] = "a" * 40
        self.server.tags["github"]["v1.0"] = "c" * 40
        with self.assertRaisesRegex(ValueError, "different commit"):
            self.stage()
        self.assertFalse(any(self.server.releases.values()))

    def test_fast_forward_plan_and_divergence(self):
        git = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        def run(*args):
            return subprocess.check_output(git + list(args), cwd=self.root, text=True, stderr=subprocess.PIPE).strip()
        run("init", "-q", "-b", "main")
        run("commit", "-q", "--allow-empty", "-m", "origin")
        old = run("rev-parse", "HEAD")
        run("commit", "-q", "--allow-empty", "-m", "Gitea merge")
        revision = run("rev-parse", "HEAD")
        self.server.main.update(gitea=revision, github=old)
        build = read_build(self.root)
        stage(self.forges, build, revision, dry=True, repo_root=self.root)
        self.assertEqual(self.server.main["github"], old)
        self.assertFalse(any(self.server.releases.values()))
        with self.assertRaisesRegex(ValueError, "Confirm publication"):
            stage(self.forges, build, revision, repo_root=self.root)
        run("checkout", "-q", "--detach", old)
        run("commit", "-q", "--allow-empty", "-m", "GitHub-only change")
        self.server.main["github"] = run("rev-parse", "HEAD")
        with self.assertRaisesRegex(ValueError, "cannot fast-forward"):
            stage(self.forges, build, revision, publish_tag="v1.0", repo_root=self.root)
        self.assertFalse(any(self.server.releases.values()))

    def test_publisher_imports_from_another_directory(self):
        script = Path(__file__).resolve().parents[1] / "build_tools/scripts/stage_release.py"
        result = subprocess.run([sys.executable, "-E", "-B", str(script), "--help"],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--dry", result.stdout)

    def test_explicit_tag_and_loopback(self):
        with self.assertRaisesRegex(ValueError, "Explicit publication"):
            self.stage("v2")
        with self.assertRaisesRegex(ValueError, "loopback"):
            Forge("http://example.org/api/v1", "team/app", "test", ssh_tunnel=True)
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            Forge("http://127.0.0.1:3002/api/v1", "team/app", "test")

    @unittest.skipUnless(os.name == "nt", "Windows batch entry point")
    def test_release_bat_dry_from_clean_checkout(self):
        source = Path(__file__).resolve().parent
        if source.name == "tests":
            source = source.parent
        shutil.copyfile(source / "release.bat", self.root / "release.bat")
        # Exercise the Windows argument forwarding without network or production credentials.
        (self.root / "build_tools/scripts").mkdir(parents=True)
        shutil.copyfile(source / "build_tools/release.bat", self.root / "build_tools/release.bat")
        (self.root / "build_tools/scripts/stage_release.py").write_text("import sys; assert '--dry' in sys.argv and '--publish-tag' not in sys.argv")
        result = subprocess.run(["cmd.exe", "/d", "/c", "release.bat", "dry"], cwd=self.root,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertFalse(any(self.server.releases.values()))


if __name__ == "__main__":
    unittest.main()
