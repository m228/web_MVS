import hashlib
import io
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.error import URLError
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import delta_update
import update_http
import updater


def test_original_105_uses_pinned_full_download(monkeypatch):
    def metadata(url):
        return {"tag_name": "v3.0.105", "assets": [{"name": n, "digest": None} for n in updater.LEGACY_105]}
    monkeypatch.setattr(updater, "_json_url", metadata)
    manifest, archive = updater._source_release("Gitea")["assets"]
    assert manifest["digest"] == updater.LEGACY_105["components.json"]
    assert archive["digest"] == updater.LEGACY_105[archive["name"]]
    with pytest.raises(delta_update.FullDownloadNeeded):
        updater._file_hashes(archive)
    manifest["digest"] = "sha256:" + "0" * 64
    monkeypatch.setattr(updater, "_json_url", lambda url: {"tag_name":"v3.0.105", "assets":[manifest]})
    with pytest.raises(ValueError, match="SHA-256"):
        updater._source_release("GitHub")
    monkeypatch.setattr(updater, "_json_url", lambda url: {**metadata(url), "tag_name":"v3.0.106"})
    with pytest.raises(ValueError, match="контрольная сумма"):
        updater._source_release("Gitea")


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.calls.append(self.path)
        if self.path == "/github/releases/latest":
            self.server.github_gate.wait(4)
        body = self.server.routes.get(self.path)
        if body is None:
            return self.send_error(503)
        if self.server.range_enabled and self.path.endswith(".zip") and self.headers.get("Range"):
            source = self.path.split("/")[1]
            blocks = self.server.blocks[source]
            if source == "gitea" and len(blocks) == 4:
                return self.send_error(503)
            start,end = map(int,re.fullmatch(r"bytes=(\d+)-(\d+)",self.headers["Range"]).groups())
            blocks.append((start,end))
            self.send_response(206)
            self.send_header("Content-Range",f"bytes {start}-{end}/{len(body)}")
            body = body[start:end+1]
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def release(server, source, tag="v1.0.1", invalid_manifest=False):
    name = "web_MVS_v1.0.1.zip"
    files = {name: server.archive, "components.json": b"{}" if invalid_manifest else json.dumps(
        {"release": tag[1:], "components": {"main": {"version": "1.0.1", "tag": tag, "asset": name}}}).encode()}
    assets = []
    for file, body in files.items():
        assets.append({"name": file, "size": len(body), "digest": "sha256:"+hashlib.sha256(body).hexdigest()})
        server.routes[f"/{source}/assets/{tag}/{file}"] = body
    meta = json.dumps({"tag_name": tag, "assets": assets}).encode()
    server.routes[f"/{source}/releases/latest"] = server.routes[f"/{source}/releases/tags/{tag}"] = meta


@pytest.fixture
def sources(tmp_path, monkeypatch):
    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        server.github_gate = threading.Event()
        server.github_gate.set()
        server.calls = []
        server.routes = {}
        server.range_enabled = False
        server.blocks = {"gitea":[],"github":[]}
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("_internal/VERSION", "1.0.1")
            archive.writestr("web_MVS.exe", b"fixture")
        server.archive = data.getvalue()
        for source in ("gitea","github"):
            release(server, source)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        for key,value in {"GITEA_LATEST":base+"/gitea/releases/latest", "API_LATEST":base+"/github/releases/latest",
                          "GITHUB_ASSETS":base+"/github/assets", "_meta_cache":None, "_github_probe":None, "_tag_cache":{},
                          "_sources":{"Gitea":"unknown","GitHub":"unknown"}, "_selected_source":None, "_latest_extra":{},
                          "STAGING":tmp_path/"staging", "STAGED":tmp_path/"staging"/"staged",
                          "read_version":lambda:"1.0.0", "is_frozen":lambda:True, "_app_dir":lambda:tmp_path/"app"}.items():
            monkeypatch.setattr(updater,key,value)
        try:
            yield server
        finally:
            server.github_gate.set()
            if updater._github_probe:
                try:
                    updater._github_probe.result(timeout=5)
                except OSError:
                    pass
            server.shutdown()


def test_primary_does_not_wait_for_reserve_and_reserve_check_has_ttl(sources):
    sources.github_gate.clear()
    result = updater.check_latest()
    assert result["source"] == "Gitea" and result["sources"]["GitHub"] == "pending"
    sources.github_gate.set()
    updater._github_probe.result(2)
    assert updater.source_state()["sources"] == {"Gitea":"up","GitHub":"up"}
    assert updater.check_latest()["source"] == "Gitea"
    assert sources.calls.count("/github/releases/latest") == 1


def test_primary_down_and_both_offline(sources):
    del sources.routes["/gitea/releases/latest"]
    result = updater.check_latest()
    assert result["source"] == "GitHub" and result["sources"]["Gitea"] == "down"
    del sources.routes["/github/releases/latest"]
    updater._github_probe_at = -updater.PROBE_TTL
    result = updater.check_latest()
    assert result["error"] and not result["update_available"] and result["source"] is None
    assert result["sources"] == {"Gitea":"down", "GitHub":"down"}


def test_invalid_manifest_uses_pinned_version(sources):
    release(sources, "gitea", invalid_manifest=True)
    release(sources, "github", tag="v1.0.2")
    assert updater.check_latest()["source"] == "GitHub"
    assert "/github/releases/tags/v1.0.1" in sources.calls
    release(sources,"github",invalid_manifest=True)
    assert updater.check_latest()["error"]


def test_download_falls_back_to_same_tag(sources):
    assert updater.check_latest()["source"] == "Gitea"
    release(sources,"github",tag="v1.0.2")
    del sources.routes["/gitea/assets/v1.0.1/web_MVS_v1.0.1.zip"]
    result = updater.download_latest(extract=True)
    assert result["ok"] and result["source"] == "GitHub"
    assert updater.staged_version() == "1.0.1" and (updater.STAGED/"web_MVS.exe").read_bytes() == b"fixture"
    assert "/github/assets/v1.0.2/web_MVS_v1.0.1.zip" not in sources.calls


def test_corrupt_mirror_zip_never_ready(sources):
    updater.check_latest()
    for source in ("gitea", "github"):
        sources.routes[f"/{source}/assets/v1.0.1/web_MVS_v1.0.1.zip"] = b"x"*len(sources.archive)
    result = updater.download_latest(extract=False)
    assert not result["ok"] and updater.staged_zip() is None


def test_full_primary_works_without_looking_up_corrupt_reserve(sources):
    updater.check_latest()
    sources.routes["/github/releases/tags/v1.0.1"] = b"invalid"
    result = updater.download_latest(extract=False)
    assert result["ok"] and result["source"] == "Gitea"
    assert "/github/releases/tags/v1.0.1" not in sources.calls
    assert not any(url.startswith("/github/assets/") for url in sources.calls)


def test_range_interruption_continues_on_exact_mirror(sources,tmp_path):
    sources.range_enabled = True
    app = tmp_path / "app"
    app.mkdir()
    same = b"k" * (8 << 20)
    (app / "unchanged.dat").write_bytes(same)
    changed = os.urandom(2 << 20)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("web_MVS.exe",changed)
        archive.writestr("unchanged.dat",same)
        archive.writestr("_internal/VERSION",b"1.0.1")
    sources.archive = data.getvalue()
    for source in ("gitea","github"):
        release(sources,source)
    assert updater.check_latest()["source"] == "Gitea"
    result = updater.download_latest(extract=True,delta_only=True)
    assert result["ok"] and result["source"] == "GitHub" and result["delta"]["reused"] > 0
    assert set(sources.blocks["gitea"]).isdisjoint(sources.blocks["github"])
    assert (updater.STAGED/"web_MVS.exe").read_bytes() == changed and updater.staged_version() == "1.0.1"


def test_manual_probe_cannot_switch_active_download(sources,monkeypatch):
    assert updater.check_latest()["source"] == "Gitea"
    updater._github_probe.result()
    monkeypatch.setattr(updater, "_manual_requests", {})
    real_release, real_delta = updater._source_release, updater._try_delta
    active, proceed = {s: threading.Event() for s in ("Gitea","GitHub","probe")}, {
        s: threading.Event() for s in ("Gitea","GitHub","probe")
    }

    def wait_for_step(name):
        active[name].set()
        assert proceed[name].wait(5)

    def read_release(source, tag=None):
        if source == "Gitea" and tag is None:
            wait_for_step("probe")
        return real_release(source, tag)

    def transfer(asset, *args, errors):
        source = asset["_source"]
        wait_for_step(source)
        if source == "Gitea":
            errors.append(OSError("fixture: primary connection interrupted"))
            return None
        return real_delta(asset, *args, errors=errors)

    monkeypatch.setattr(updater, "_source_release", read_release)
    monkeypatch.setattr(updater, "_try_delta", transfer)
    with ThreadPoolExecutor(2) as pool:
        try:
            download = pool.submit(updater.download_latest, False)
            assert active["Gitea"].wait(3)
            manual = pool.submit(updater.check_source, "Gitea")
            assert active["probe"].wait(3)
            state = updater.source_state()
            assert state["sources"]["Gitea"] == "pending"
            assert state["source"] == state["active_source"] == "Gitea"
            proceed["Gitea"].set()
            assert active["GitHub"].wait(3)
            assert updater.source_state()["active_source"] == "GitHub"
            proceed["probe"].set()
            state = manual.result(3)
            assert state["source"] == state["active_source"] == "GitHub"
            proceed["GitHub"].set()
            result = download.result(3)
            assert result["ok"] and result["source"] == "GitHub"
        finally:
            for event in proceed.values():
                event.set()


def test_manual_check_only_one_source_and_late_probe_discarded(sources,monkeypatch):
    updater.check_latest()
    updater._github_probe.result()
    sources.calls.clear()
    monkeypatch.setattr(updater,"_manual_requests",{})
    late_epoch = updater._status("Gitea","pending")
    del sources.routes["/gitea/releases/latest"]
    result = updater.check_source("Gitea")
    assert result["sources"]["Gitea"] == "down" and result["source"] == "GitHub"
    updater._status("Gitea","up",epoch=late_epoch)
    assert updater.source_state()["sources"]["Gitea"] == "down"
    updater.check_source("Gitea")
    assert sources.calls == ["/gitea/releases/latest"]


def test_timeout_classification_and_selection(sources,monkeypatch):
    updater.check_latest()
    updater._github_probe.result()
    monkeypatch.setattr(updater,"_manual_requests",{})
    def timeout(*args):
        raise URLError(TimeoutError("timeout"))
    monkeypatch.setattr(updater,"_source_release",timeout)
    assert updater.check_source("Gitea")["source"] == "GitHub"
    result = updater.check_source("GitHub")
    assert result["sources"] == {"Gitea":"timeout","GitHub":"timeout"} and result["source"] is None


@pytest.mark.parametrize("declared", [None, "4"])
def test_short_full_response_does_not_count_as_progress(tmp_path, monkeypatch, declared):
    class ShortResponse(io.BytesIO):
        status = 200
        headers = {} if declared is None else {"Content-Length": declared}
    calls = []
    def short_response(req, timeout):
        calls.append(req.get_header("Range"))
        assert len(calls) <= 1, "same short HTTP 200 must not extend the no-progress retry limit"
        return ShortResponse(b"data")
    partial = tmp_path / "short.dl"
    partial.write_bytes(b"data")
    monkeypatch.setattr(update_http, "urlopen", short_response)
    with pytest.raises(OSError if declared is None else ValueError):
        updater._download_resumable("https://example.invalid/a.zip", partial, 5, float("inf"), max_idle=1)
    assert calls == ["bytes=4-"]


def test_file_hash_list_requires_exact_contents_and_members(tmp_path):
    archive = tmp_path/"app.zip"
    name = "файл с пробелами"
    checksum = hashlib.sha256(b"a").hexdigest()
    with zipfile.ZipFile(archive,"w") as z:
        z.writestr(name,b"a")
    delta_update._verify_files(archive,{name:checksum})
    for expected in ({}, {name:"0"*64}, {name:checksum,"extra":checksum}):
        with pytest.raises(delta_update.DeltaError):
            delta_update._verify_files(archive,expected)
    with zipfile.ZipFile(archive,"a") as z, pytest.warns(UserWarning):
        z.writestr(name,b"a")
    with pytest.raises(delta_update.DeltaError):
        delta_update._verify_files(archive,{name:checksum})


@pytest.mark.skipif(os.name != "nt",reason="Windows proxy rules")
def test_gateway_retains_proxy_and_invalidates_routing(monkeypatch):
    import urllib.request
    calls = []
    revision = [1]
    monkeypatch.setattr(update_http, "_route", None)
    monkeypatch.setattr(update_http, "_registry_revision", lambda: revision[0])
    monkeypatch.setattr(urllib.request, "getproxies_environment", lambda:{})
    monkeypatch.setattr(urllib.request, "getproxies", lambda:{"https":"http://proxy.test:8080"})
    monkeypatch.setattr(urllib.request, "proxy_bypass", lambda host:calls.append(host) or False)
    class Capture:
        def __init__(self, handler):
            self.handler=handler
        def open(self, request, timeout):
            self.handler.https_open(request)
            return request.host
    monkeypatch.setattr(urllib.request, "build_opener", Capture)
    for stamp in (1,1,2):
        revision[0] = stamp
        req=urllib.request.Request(update_http.GATEWAY+"/releases/latest")
        assert update_http.urlopen(req,timeout=1) == "proxy.test:8080"
        assert req._tunnel_host == "176.108.253.66"
    assert calls == ["176.108.253.66"]*2
