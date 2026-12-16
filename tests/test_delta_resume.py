import collections
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import delta_update as du


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        archive = self.server.archive
        start, end = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers["Range"]).groups())
        size = archive.stat().st_size
        if self.path == "/primary" and len(self.server.sent[self.path]) == 12:
            self.server.failed.set()
            self.send_error(503)
            return
        self.send_response(206)
        reported_start = start + 1 if self.path == "/invalid" else start
        self.send_header("Content-Range", f"bytes {reported_start}-{end}/{size}")
        self.send_header("Content-Length", str(end-start+1))
        self.end_headers()
        with archive.open("rb") as f:
            f.seek(start)
            data = f.read(end-start+1)
        self.server.sent[self.path].append((start,end))
        self.wfile.write(data)


def test_process_restart_and_mirror(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    mib = 2 ** 20
    with zipfile.ZipFile(tmp_path / "release.zip", "w", zipfile.ZIP_STORED) as target:
        target.writestr("changed.bin", os.urandom(10 * mib))
        with (app / "unchanged.bin").open("wb") as disk, target.open("unchanged.bin", "w") as archive:
            for _ in range(90):
                chunk = b"u" * mib
                disk.write(chunk)
                archive.write(chunk)
    release = tmp_path / "release.zip"
    with release.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        server.archive = release
        server.failed = threading.Event()
        server.sent = collections.defaultdict(list)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        child = """import delta_update as du,sys,json
from pathlib import Path
p=Path(sys.argv[1])
print(json.dumps(du.fetch_delta(sys.argv[2], (p/'release.zip').stat().st_size, p/'app', p/'out.zip', cache_dir=p/'resume', asset_sha256=sys.argv[3])))"""
        def run(endpoint, sha):
            return subprocess.Popen([sys.executable, "-B", "-c", child, str(tmp_path), url+endpoint, sha], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        proc = run("/primary", digest)
        try:
            assert server.failed.wait(20)
        finally:
            proc.kill()
            proc.communicate()
        cache_before = list((tmp_path / "resume").glob("*.sqlite3"))
        assert len(cache_before) == 1
        # A same-size asset carrying a different declared digest cannot inherit these blocks.
        bad = run("/invalid", "0"*64)
        _, error = bad.communicate(timeout=20)
        assert bad.returncode and b"Content-Range" in error
        assert server.sent["/invalid"][0] == server.sent["/primary"][0]
        assert len(list((tmp_path / "resume").glob("*.sqlite3"))) == 2
        assert not (tmp_path / "out.zip").exists()
        resumed = run("/mirror", digest)
        stats, err = resumed.communicate(timeout=40)
        assert resumed.returncode == 0, err
        stats = json.loads(stats)
        first = server.sent["/primary"]
        second = server.sent["/mirror"]
        assert set(first).isdisjoint(second)
        nfirst = sum(b-a+1 for a,b in first)
        nsecond = sum(b-a+1 for a,b in second)
        assert stats["fetched"] == nsecond and stats["reused"] >= nfirst
        assert 10*mib <= nfirst+nsecond < 11*mib
        assert not cache_before[0].exists()
        server.shutdown()
    with zipfile.ZipFile(release) as original, zipfile.ZipFile(tmp_path / "out.zip") as rebuilt:
        assert rebuilt.testzip() is None and rebuilt.namelist() == original.namelist()
        for name in original.namelist():
            with original.open(name) as a, rebuilt.open(name) as b:
                assert hashlib.file_digest(a,"sha256").digest() == hashlib.file_digest(b,"sha256").digest()
    print({"total_zip":release.stat().st_size, "primary_bytes":nfirst, "mirror_bytes":nsecond,
           "primary_requests":len(first), "mirror_requests":len(second), "stats":stats})
