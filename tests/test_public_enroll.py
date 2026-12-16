"""Public receiver enrollment, including upgrades with working legacy tokens."""
import json
import secrets
import urllib.request

import pytest

import enroll_client as ec
import sysmon


@pytest.fixture
def factory(tmp_path, monkeypatch):
    sysmon.close()
    monkeypatch.setattr(sysmon, "DB_PATH", tmp_path / "sysmon.db")
    monkeypatch.setattr(sysmon, "CONFIG_PATH", tmp_path / "monitor.json")
    monkeypatch.setattr(sysmon, "log_event", lambda *a: None)

    def start(post):
        agent = sysmon.Agent(sources={})
        agent._installed = True
        agent.enroller.post = post
        return agent

    yield start
    sysmon.close()


@pytest.mark.parametrize("upgrade", [False, True])
def test_transition(factory, monkeypatch, upgrade):
    if upgrade:
        sysmon.save_config(dict(url="http://127.0.0.1:8769", enabled=True, plant="Завод",
                                token=secrets.token_urlsafe(24), auto_enroll=False, interval_s=180))
        with pytest.raises(ValueError):
            sysmon.save_config(dict(url=ec.PUBLIC_URL))
    old = sysmon.load_config()
    issued = secrets.token_urlsafe(24)
    calls = []

    def register(url, data):
        assert url == ec.PUBLIC_URL + "/enroll"
        assert set(data) == {"mode", "secret", "version", "name"}
        assert data["mode"] == "automatic-v1"
        assert not old["token"] or old["token"] not in json.dumps(data)
        calls.append(data)
        if len(calls) == 1:
            return 200, dict(ok=True, status="pending"), ""
        return 200, dict(ok=True, status="approved", name="Имя из панели", token=issued), ""

    probes = []
    def post(url, token, body, proxy):
        if url == old["url"] + "/ingest":
            assert token == old["token"]
            return True, 200, ""
        assert url == ec.PUBLIC_URL + "/ingest" and token == issued and proxy
        assert body["events"] == []
        probes.append(url)
        return (False, None, "offline") if len(probes) == 1 else (True, 200, "")

    monkeypatch.setattr(sysmon, "_post", post)
    a = factory(register)
    a._enroll(1)
    a._enroll(59)
    assert len(calls) == 1 and sysmon.load_config() == old
    if upgrade:
        assert a.send()["ok"]
    a = factory(register)
    a._enroll(61)
    assert calls[0] == calls[1] and sysmon.load_config() == old
    assert a.enroller.status["state"] == "verifying"
    if upgrade:
        assert a.send()["ok"]
    a = factory(register)
    a._enroll(122)
    cfg = sysmon.load_config()
    assert cfg["token"] == issued and cfg["plant"] == "Имя из панели"
    assert cfg["interval_s"] == old["interval_s"] and cfg["url"] == ec.PUBLIC_URL
    assert cfg["enabled"] and not cfg["allow_http"]
    assert not a.enroller.path.exists()
    a = factory(register)
    a._enroll(999)
    assert a.enroll_now()["state"] == "has_token" and len(calls) == 2
    with pytest.raises(ValueError):
        sysmon.save_config(dict(url="http://localhost:8769"))


def test_rejection_survives_restart(factory):
    sent = []
    def post(url, data):
        sent.append(data["secret"])
        return 200, dict(ok=True, status="rejected" if len(sent) == 1 else "pending"), ""
    a = factory(post)
    a._enroll(1)
    a = factory(post)
    a._enroll(50000)
    assert len(sent) == 1 and a.enroller.status["state"] == "rejected"
    assert a.enroll_now()["state"] == "pending" and sent[0] != sent[1]


def test_retry_and_source_checkout(factory):
    calls = []
    def offline(url, data):
        calls.append(url)
        return None, None, "offline"
    a = factory(offline)
    a._installed = False
    a._enroll(0)
    assert not calls
    a._installed = True
    for t in (0, 5, 59, 60, 120, 179, 180):
        a._enroll(t)
    assert calls == [ec.PUBLIC_URL + "/enroll"] * 3


def test_no_redirects(monkeypatch):
    original = urllib.request.build_opener
    seen = []
    def inspect(*args):
        opener = original(*args)
        redirects = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
        seen.append([type(h) for h in redirects])
        opener.open = lambda *a, **k: (_ for _ in ()).throw(OSError())
        return opener
    monkeypatch.setattr(urllib.request, "build_opener", inspect)
    ec.post_json(ec.PUBLIC_URL + "/enroll", {})
    sysmon._post(ec.PUBLIC_URL + "/ingest", "", {})
    assert seen == [[ec.NoRedirect], [ec.NoRedirect]]
