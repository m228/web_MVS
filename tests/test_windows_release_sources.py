"""Windows PowerShell downloads local fixture releases using the shipped entry point."""
import hashlib
import io
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")


@pytest.mark.parametrize("case", ["gitea", "metadata-down", "manifest-down", "missing-new-hash", "part", "no-digest", "etag", "oversize", "mismatch", "different-size"])
def test_service_sources(tmp_path, case):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("motion_engine.py", b"#" * 131072)
    blob = buffer.getvalue()
    digest = "sha256:" + hashlib.sha256(blob).hexdigest()
    name = "motion_service_v1.1.zip"
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            source, path = self.path[1:].split("/", 1)
            host = f"http://127.0.0.1:{self.server.server_port}/{source}"
            if path == "assets/v1.2/components.json":
                path = "manifest"
            elif path == f"assets/v1.1/{name}":
                path = "zip"
            offset = self.headers.get("Range")
            hits.append((source, path, offset))
            code, content = 200, "application/json"
            size = None
            if path in ("releases/latest", "releases/tags/v1.2"):
                if source == "gitea" and case == "metadata-down":
                    return self.send_error(503)
                tag = "v3.0.104" if case == "missing-new-hash" and source == "gitea" else "v1.2"
                data = {"tag_name": tag, "assets": [{"name": "components.json",
                                                        "browser_download_url": host + "/manifest"}]}
            elif path == "manifest":
                if source == "gitea" and case == "manifest-down":
                    return self.send_error(503)
                data = {"release":"1.2", "components":{"main":{"version":"1.2"}, "motion":{
                    "version":"1.1", "tag":"v1.1", "asset":name}}}
            elif path == "releases/tags/v1.1":
                checksum = None if source == "gitea" and case in ("no-digest","etag") else digest
                if case == "mismatch" and source == "github":
                    checksum = "sha256:" + "0" * 64
                size = len(blob) + int(case == "different-size" and source == "github")
                data = {"tag_name":"v1.1","assets":[{"name":name, "size":size,
                                                      "digest":checksum,"browser_download_url":host+"/zip"}]}
                size = None
            elif path == "zip":
                data, content = blob, "application/octet-stream"
                if source == "gitea" and case == "oversize":
                    data = blob + b"extra"
                elif source == "gitea" and case == "etag" and offset is None:
                    size, data = len(blob), blob[:32768]
                elif source == "gitea" and case in ("part","no-digest","mismatch","different-size"):
                    if sum(h[:2]==("gitea","zip") for h in hits) > 1:
                        return self.send_error(503)
                    size, data = len(blob), blob[:32768]
                elif offset:
                    start = int(offset[6:].rstrip("-"))
                    code, data = 206, blob[start:]
            else:
                return self.send_error(404)
            if not isinstance(data, bytes):
                data = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", content)
            if case == "etag":
                self.send_header("ETag", '"immutable-1"')
            self.send_header("Content-Length", str(size if size else len(data)))
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{len(blob)-1}/{len(blob)}")
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(data)

        def do_HEAD(self):
            if case != "etag":
                return self.send_error(405)
            self.send_response(200)
            self.send_header("ETag", '"immutable-1"')
            self.send_header("Content-Length", str(len(blob)))
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        address = f"http://127.0.0.1:{server.server_port}"
        script = (ROOT / "update.ps1").read_text("utf-8-sig")
        script = script.replace("https://github.com/$repo/releases/download", address + "/github/assets").replace(
            "https://176.108.253.66/updates", address + "/gitea").replace(
            "https://api.github.com/repos/$repo", address + "/github").replace("[int]$maxPauseSec = 60", "[int]$maxPauseSec = 0")
        (tmp_path / "update.ps1").write_text(script, encoding="utf-8-sig")
        entry = tmp_path / "UpdaterMotion.ps1"
        entry.write_bytes((ROOT / entry.name).read_bytes())
        command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(entry)]
        if case == "gitea":
            # Run the actual .bat on an installed service without invoking setup.bat.
            bat = tmp_path / "UpdaterMotion.bat"
            bat.write_bytes((ROOT / bat.name).read_bytes())
            python = tmp_path / "motion_service" / ".venv" / "Scripts" / "python.exe"
            python.parent.mkdir(parents=True)
            python.touch()
            command = ["cmd.exe", "/d", "/c", str(bat)]
        proc = subprocess.run(command,
                              env={k:v for k,v in os.environ.items() if k.upper() != "PSMODULEPATH"},
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=90)
        main = tmp_path / "motion_service" / "motion_engine.py"
        if case in ("mismatch","different-size"):
            assert proc.returncode != 0 and not main.exists()
            assert not any(h[:2] == ("github","zip") for h in hits)
        else:
            assert proc.returncode == 0, (proc.stdout + proc.stderr).decode("utf-8","replace")
            assert main.read_bytes() == b"#" * 131072
            if case != "gitea":
                assert not (tmp_path / "motion_service" / ".venv").exists()
            if case == "part":
                assert ("github","zip","bytes=32768-") in hits
            if case in ("no-digest","missing-new-hash","oversize"):
                assert ("github","zip",None) in hits
            if case == "etag":
                assert ("gitea","zip","bytes=32768-") in hits
            if case in ("gitea","etag"):
                assert not any(h[0] == "github" for h in hits)
        if case == "manifest-down":
            assert ("github", "releases/tags/v1.2", None) in hits
        if case in ("manifest-down", "part", "no-digest","mismatch","different-size", "oversize"):
            assert not any(h[:2] == ("github","releases/latest") for h in hits)
    finally:
        server.shutdown()
        server.server_close()


def test_process_selection_is_limited_to_installation(tmp_path):
    root = tmp_path / "MaxVision"
    other = tmp_path / "MaxVision-copy"
    processes = []
    try:
        for folder in (root, other):
            folder.mkdir()
            for name in ("MaxVision.exe", "web_MVS.exe"):
                exe = folder / name
                shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32/cmd.exe", exe)
                processes.append(subprocess.Popen([str(exe), "/d", "/q", "/k"], stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW))
        assert all(proc.poll() is None for proc in processes)
        # Inspect the exact set Stop-App would stop, without terminating any application.
        source = (ROOT / "update.ps1").read_text("utf-8-sig")
        functions = source[source.index("$ExeNames = @("):source.index("function Stop-App")]
        script = tmp_path / "selection.ps1"
        script.write_text("param($Root)\n" + functions + "\nGet-AppProcess | ForEach-Object { $_.Id }",
                          encoding="utf-8-sig")
        result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), str(root)],
                                check=True, capture_output=True, timeout=30)
        assert set(map(int, result.stdout.split())) == {proc.pid for proc in processes[:2]}
    finally:
        for proc in processes:
            proc.kill()
            proc.communicate(timeout=10)
