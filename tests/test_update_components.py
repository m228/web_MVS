"""Выбор компонентов обновления: основное приложение + дополнения (cv_service, video_service, motion_service, level_service, voice_service).

Бэкенд (updater.components_info / parse_components / run_update_script) и сам update.ps1 — на «песочнице»: фальшивый
дополнительный сервис в zip (с маркером, VERSION и своим setup.bat, который создаёт .venv), без сети и без админа.
"""
import subprocess
import time
import sys
import zipfile
from pathlib import Path

import pytest

import updater

ROOT = Path(__file__).resolve().parent.parent


def test_parse_components_known_keys_only():
    assert updater.parse_components("main, CV;bogus motion main level") == ["main", "cv", "motion", "level"]
    assert updater.parse_components("") == [] and updater.parse_components(None) == []


def test_components_info_versions_installed_and_remembered(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "DATA_DIR", tmp_path)
    (tmp_path / "video_service").mkdir()
    (tmp_path / "video_service" / "render.py").write_text("", encoding="utf-8")
    (tmp_path / "video_service" / "VERSION").write_text("v1.9.10\r\n", encoding="utf-8")
    (tmp_path / "update_choice.json").write_text('{"components": ["main", "video", "bogus"]}', encoding="utf-8")
    info = updater.components_info()
    by = {c["key"]: c for c in info["components"]}
    assert list(by) == ["main", "cv", "video", "motion", "level", "voice"]
    assert by["video"]["installed"] is True and by["video"]["version"] == "1.9.10"
    assert by["cv"]["installed"] is False and by["cv"]["heavy"] is True and by["motion"]["installed"] is False
    assert by["level"]["installed"] is False and by["level"]["heavy"] is True, "уровень — тяжёлое дополнение (torch): первая установка с подтверждением"
    (tmp_path / "level_service").mkdir()
    (tmp_path / "level_service" / "seg_model.py").write_text("", encoding="utf-8")
    assert {c["key"]: c for c in updater.components_info()["components"]}["level"]["installed"] is True, "маркер level_service — seg_model.py"
    assert info["remembered"] == ["main", "video"], "неизвестные ключи в прошлом выборе отбрасываются"


def test_run_update_script_passes_selection(tmp_path, monkeypatch):
    (tmp_path / "update.ps1").write_text("", encoding="utf-8")
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "_app_dir", lambda: tmp_path)
    calls = []
    monkeypatch.setattr(updater.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd))
    r = updater.run_update_script(8000, components="motion,cv", yes=True)
    cmd = calls[-1]
    assert r["ok"] and r["restart"] is False and r["components"] == ["motion", "cv"]
    assert cmd[cmd.index("-Components") + 1] == "motion,cv" and "-NoMenu" in cmd and "-Yes" in cmd
    r = updater.run_update_script(8000)                                    # без выбора — как раньше: только основное приложение
    assert r["components"] == ["main"] and r["restart"] is True and "-Yes" not in calls[-1]
    r = updater.run_update_script(8000, staged=True, components="motion")
    assert r["ok"] is False and "основное приложение" in r["error"], "скачанный архив — это основное приложение"


def test_run_update_script_no_browser_only_if_script_knows_it(tmp_path, monkeypatch):
    """Первое обновление идёт СТАРЫМ update.ps1: незнакомый -NoBrowser уронил бы запуск, поэтому ключ передаётся только знающему его скрипту."""
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "_app_dir", lambda: tmp_path)
    calls = []
    monkeypatch.setattr(updater.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd))
    (tmp_path / "update.ps1").write_text("param([switch]$Force)", encoding="utf-8")
    r = updater.run_update_script(8000, no_browser=True)
    assert r["ok"] and r["no_browser"] is False and "-NoBrowser" not in calls[-1]
    (tmp_path / "update.ps1").write_text("param([switch]$Force, [switch]$NoBrowser)", encoding="utf-8")
    r = updater.run_update_script(8000, no_browser=True)
    assert r["ok"] and r["no_browser"] is True and "-NoBrowser" in calls[-1]
    r = updater.run_update_script(8000)                                    # без просьбы — ключа нет
    assert r["no_browser"] is False and "-NoBrowser" not in calls[-1]


def test_update_log_tail_since(tmp_path, monkeypatch):
    """Страница ловит ход и ошибку апдейтера по update.log: только строки с момента запуска, без метки времени, BOM и мусор пропускаются."""
    import time as _t
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "_app_dir", lambda: tmp_path)
    assert updater.update_log_tail() == [], "файла нет — пусто"
    since = _t.mktime(_t.strptime("2026-10-30 12:00:00", "%Y-%m-%d %H:%M:%S"))
    (tmp_path / "update.log").write_bytes(("﻿2026-10-30 11:59:00 старая строка\r\n"
                                           "2026-10-30 12:00:01 скачиваю web_MVS_v2.0.27.zip (77,0 МБ)...\r\n"
                                           "не строка лога\r\n"
                                           "2026-10-30 12:03:10 ОШИБКА: не удалось узнать последнюю версию\r\n").encode("utf-8"))
    assert updater.update_log_tail(since) == ["скачиваю web_MVS_v2.0.27.zip (77,0 МБ)...", "ОШИБКА: не удалось узнать последнюю версию"]
    assert len(updater.update_log_tail(0)) == 3 and updater.update_log_tail(0, limit=1) == ["ОШИБКА: не удалось узнать последнюю версию"]
    monkeypatch.setattr(updater, "is_frozen", lambda: False)
    assert updater.update_log_tail(since) == [], "из исходников — пусто"


# ───────────────────────────── update.ps1 на песочнице ─────────────────────────────
pytestmark_win = pytest.mark.skipif(sys.platform != "win32", reason="update.ps1 — только Windows PowerShell")


def _fake_addon_zip(path: Path, version: str):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("render.py", "# fake")
        z.writestr("VERSION", version + "\r\n")
        z.writestr("requirements.txt", "# none\r\n")
        z.writestr("setup.bat", "@echo off\r\nmkdir .venv\\Scripts\r\ntype nul > .venv\\Scripts\\python.exe\r\necho setup done\r\npause\r\n")


def _fake_level_zip(path: Path, version: str):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("seg_model.py", "# fake")
        z.writestr("server.py", "# fake")
        z.writestr("VERSION", version + "\r\n")
        z.writestr("requirements.txt", "# none\r\n")
        z.writestr("setup.bat", "@echo off\r\nmkdir .venv\\Scripts\r\ntype nul > .venv\\Scripts\\python.exe\r\necho setup done\r\npause\r\n")


def _run_update(root: Path, zips: Path, *args):
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(root / "update.ps1"), "-Root", str(root),
           "-NoElevate", "-NoMenu", "-NoPython", "-ZipDir", str(zips), *args]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout + p.stderr


@pytestmark_win
def test_update_ps1_parses():
    cmd = ["powershell", "-NoProfile", "-Command",
           "$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$null,[ref]$e); $e.Count" % (ROOT / "update.ps1")]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout.strip()
    assert out == "0", "в update.ps1 ошибки разбора: %s" % out


@pytestmark_win
def test_update_ps1_installs_updates_and_skips_addon(tmp_path):
    root, zips = tmp_path / "каталог с пробелом", tmp_path / "zips"
    root.mkdir(); zips.mkdir()
    (root / "update.ps1").write_bytes((ROOT / "update.ps1").read_bytes())
    _fake_addon_zip(zips / "video_service_v2.0.0.zip", "2.0.0")

    code, out = _run_update(root, zips, "-Components", "video")                    # первая установка: файлы + setup.bat
    assert code == 0, out
    assert (root / "video_service" / "render.py").is_file() and (root / "video_service" / ".venv" / "Scripts" / "python.exe").is_file(), out
    assert (root / "video_service" / "VERSION").read_text().strip() == "2.0.0"
    assert '"components":["video"]' in (root / "update_choice.json").read_text(encoding="utf-8-sig").replace(" ", ""), "выбор запомнен"

    code, out = _run_update(root, zips, "-Components", "video")                    # та же версия — ничего не меняем
    assert code == 0 and "уже последняя версия" in out, out

    (zips / "video_service_v2.0.0.zip").unlink()
    _fake_addon_zip(zips / "video_service_v2.0.1.zip", "2.0.1")
    code, out = _run_update(root, zips, "-Components", "video")                    # новая версия поверх; .venv остаётся
    assert code == 0 and "2.0.0 → 2.0.1" in out, out
    assert (root / "video_service" / "VERSION").read_text().strip() == "2.0.1"
    assert (root / "video_service" / ".venv" / "Scripts" / "python.exe").is_file(), ".venv не трогаем"

    code, out = _run_update(root, zips, "-Components", "bogus")
    assert code == 1 and "неизвестный компонент" in out, out
    code, out = _run_update(root, zips, "-Components", "motion")                   # в папке нет архива motion_service
    assert code == 1 and "нет архива" in out, out
    with zipfile.ZipFile(zips / "cv_service_v2.0.1.zip", "w") as z:
        z.writestr("detector.py", "# fake")
        z.writestr("VERSION", "2.0.1\r\n")
    code, out = _run_update(root, zips, "-Components", "cv")                       # тяжёлая первая установка без -Yes
    assert code == 1 and "-Yes" in out, out


@pytestmark_win
def test_update_ps1_save_download_resumes_after_drops(tmp_path):
    """Save-Download докачивает с места обрыва (HTTP Range): обрыв связи, редирект, сервер без Range, зависание, неверная sha256."""
    import hashlib
    import http.server
    import threading

    data = bytes(i % 251 for i in range(4 * 1024 * 1024))
    sha = hashlib.sha256(data).hexdigest()
    hits = {}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            path = self.path
            n = hits[path] = hits.get(path, 0) + 1
            if path == "/redir":
                self.send_response(302)
                self.send_header("Location", "/drop2")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            rng = self.headers.get("Range")
            start = 0
            if rng and path != "/norange":
                start = int(rng.split("=")[1].split("-")[0])
                self.send_response(206)
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(data) - 1, len(data)))
            else:
                self.send_response(200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            body = data[start:]
            if path in ("/drop", "/drop2", "/norange") and n == 1:      # первая попытка: мегабайт и обрыв
                self.wfile.write(body[:1024 * 1024])
                self.wfile.flush()
                self.close_connection = True
                return
            if path == "/stall":                                        # в первый раз отдал полмегабайта, дальше молчит
                if n == 1:
                    self.wfile.write(body[:512 * 1024])
                    self.wfile.flush()
                time.sleep(20)
                return
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        src = (ROOT / "update.ps1").read_text(encoding="utf-8-sig")
        func = src[src.index("function Receive-Part"):src.index("# ---------- запуск и остановка приложения")]
        dl = tmp_path / "dl"
        base = "http://127.0.0.1:%d" % port
        size = len(data)
        calls = []
        for name, path, sh in [("a_drop", "/drop", sha), ("b_redir", "/redir", sha), ("c_norange", "/norange", sha)]:
            calls.append("Save-Download '%s%s' '%s' %d '%s' 1 10 3 1\n'%s ' + (Get-FileHash '%s' -Algorithm SHA256).Hash.ToLower()" % (
                base, path, tmp_path / (name + ".bin"), size, sh, name, tmp_path / (name + ".bin")))
        calls.append("try { Save-Download '%s/bad' '%s' %d '%s' 1 10 3 1; 'NOBAD' } catch { 'BAD ' + $_.Exception.Message }" % (
            base, tmp_path / "bad.bin", size, "0" * 64))
        calls.append("try { Save-Download '%s/stall' '%s' %d '' 1 2 2 1; 'NOSTALL' } catch { 'STALL ' + $_.Exception.Message }" % (
            base, tmp_path / "stall.bin", size))
        script = ('$ErrorActionPreference="Stop"\n[Console]::OutputEncoding=[Text.Encoding]::UTF8\n'
                  'function Log([string]$m,[string]$c=""){ Write-Host ("LOG: "+$m) }\n'
                  "$script:DlDir = '%s'\n" % dl + func + "\n" + "\n".join(calls) + "\n")
        ps1 = tmp_path / "t.ps1"
        ps1.write_text(script.replace("\\n", "\n"), encoding="utf-8-sig")
        p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=180, stdin=subprocess.DEVNULL)
        out = p.stdout + p.stderr
        for name in ("a_drop", "b_redir", "c_norange"):
            assert "%s %s" % (name, sha) in out, out                    # файл целиком и sha256 сходится
        assert "докачиваю с 1,0 МБ" in out.replace(".", ","), "после обрыва докачка идёт с места обрыва: " + out
        assert hits.get("/drop2", 0) >= 2, "редирект + Range: " + str(hits)
        assert "LOG: контрольная сумма подтверждена" in out, out
        assert "BAD контрольная сумма архива не совпала" in out, out
        assert "STALL не удалось докачать" in out and "следующий запуск продолжит" in out, out
        assert (dl / "stall.bin.part").is_file(), "недокачанное сохраняется для следующего запуска"
        assert not (tmp_path / "stall.bin").exists()
    finally:
        srv.shutdown()


# ───────────────────────────── Python для дополнений и деинсталлятор ─────────────────────────────
def _run_ps(script: str, tmp_path: Path, timeout: int = 120) -> str:
    ps1 = tmp_path / "t_py.ps1"
    ps1.write_text(script, encoding="utf-8-sig")
    p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    return p.stdout + p.stderr


def _python_section() -> str:
    src = (ROOT / "update.ps1").read_text(encoding="utf-8-sig")
    return src[src.index("# ---------- Python для дополнений"):src.index("# ---------- компоненты")]


def test_setup_bats_take_python_exe():
    """update.ps1 передаёт найденный/поставленный Python в PYTHON_EXE (PATH после установки в запущенном процессе не обновится)."""
    for d in ("cv_service", "video_service", "motion_service", "level_service", "voice_service"):
        txt = (ROOT / d / "setup.bat").read_text(encoding="utf-8", errors="replace")
        assert "if defined PYTHON_EXE set \"PY=%PYTHON_EXE%\"" in txt and '"%PY%" -m venv .venv' in txt, d
        assert "\npython -m venv" not in txt, d + ": голый python вне запасного значения"


@pytestmark_win
def test_update_ps1_python_helpers(tmp_path):
    """Найти/поставить Python: битый venv, нет установщика, чужая подпись; Find-Python не падает."""
    good_home = tmp_path / "py_home"; good_home.mkdir(); (good_home / "python.exe").write_text("", encoding="utf-8")
    broken, fine, nocfg = tmp_path / "v_broken", tmp_path / "v_fine", tmp_path / "v_nocfg"
    for d in (broken, fine, nocfg):
        d.mkdir()
    (broken / "pyvenv.cfg").write_text("home = %s\nversion = 3.12.0\n" % (tmp_path / "нет такого"), encoding="utf-8")
    (fine / "pyvenv.cfg").write_text("home = %s\nversion = 3.12.0\n" % good_home, encoding="utf-8")
    unsigned = tmp_path / "python-3.12.10-amd64.exe"; unsigned.write_text("MZ not a real installer", encoding="utf-8")
    script = ('$ErrorActionPreference="Stop"\n[Console]::OutputEncoding=[Text.Encoding]::UTF8\n'
              'function Log([string]$m,[string]$c=""){ Write-Host ("LOG: "+$m) }\n'
              "$Root = '%s'; $tmp = '%s'; $ZipDir = ''; $PythonInstaller = '%s'\n" % (tmp_path, tmp_path, tmp_path / "нет.exe")
              + _python_section() + "\n"
              "'broken=' + (Test-VenvBroken '%s')\n'fine=' + (Test-VenvBroken '%s')\n'nocfg=' + (Test-VenvBroken '%s')\n" % (broken, fine, nocfg)
              + "$f = Find-Python; 'find=' + $(if ($f) { 'ok' } else { 'none' })\n"
              "try { Ensure-Python | Out-Null; 'NOENSURE' } catch { 'ENSURE ' + $_.Exception.Message }\n"
              "try { Test-PythonInstallerSignature '%s'; 'NOSIG' } catch { 'SIG ' + $_.Exception.Message }\n" % unsigned)
    out = _run_ps(script, tmp_path)
    assert "broken=True" in out and "fine=False" in out and "nocfg=False" in out, out
    assert "find=ok" in out or "find=none" in out, out
    if "find=ok" in out:                                   # на этой машине Python есть — Ensure-Python его и вернёт, ничего не ставя
        assert "NOENSURE" in out, out
    else:
        assert "ENSURE установщик Python не найден" in out, out
    assert "SIG подпись установщика Python не подтверждена" in out, out


@pytestmark_win
def test_uninstall_ps1_venvs_and_addons(tmp_path):
    """Uninstall.ps1: -Venvs убирает только .venv, -Addons — папки целиком; основное приложение и чужие файлы не трогает."""
    p = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$null,[ref]$e); $e.Count" % (ROOT / "Uninstall.ps1")],
                       capture_output=True, text=True, timeout=60)
    assert p.stdout.strip() == "0", p.stdout + p.stderr
    root = tmp_path / "каталог с пробелом"
    for d in ("cv_service", "video_service", "motion_service", "level_service", "voice_service"):
        (root / d / ".venv" / "Scripts").mkdir(parents=True)
        (root / d / ".venv" / "Scripts" / "python.exe").write_text("", encoding="utf-8")
        (root / d / "server.py").write_text("# code", encoding="utf-8")
    (root / "cv_service" / "model").mkdir(); (root / "cv_service" / "model" / "best.pt").write_text("m", encoding="utf-8")
    (root / "web_MVS.exe").write_text("exe", encoding="utf-8")
    (root / "plate_config.json").write_text("{}", encoding="utf-8")
    (root / "Uninstall.ps1").write_bytes((ROOT / "Uninstall.ps1").read_bytes())

    def run(*args):
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(root / "Uninstall.ps1"), "-Root", str(root),
                            "-NoElevate", "-Yes", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=120, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout + r.stderr

    code, out = run("-Venvs")
    assert code == 0 and "удалено окружений: 5" in out, out
    assert not any((root / d / ".venv").exists() for d in ("cv_service", "video_service", "motion_service", "level_service", "voice_service"))
    assert (root / "cv_service" / "server.py").is_file() and (root / "cv_service" / "model" / "best.pt").is_file(), "код и модель остаются"
    code, out = run("-Venvs")
    assert code == 0 and "окружений дополнений нет" in out, out
    code, out = run("-Addons")
    assert code == 0 and "удалено дополнений: 5" in out, out
    assert not any((root / d).exists() for d in ("cv_service", "video_service", "motion_service", "level_service", "voice_service"))
    assert (root / "web_MVS.exe").is_file() and (root / "plate_config.json").is_file(), "основное приложение и данные не трогаем"


@pytestmark_win
def test_update_ps1_installs_level_service_heavy_first_install_needs_yes(tmp_path):
    """level_service ставится тем же update.ps1, что и остальные дополнения: первая установка тяжёлая (нужен -Yes), потом файлы + setup.bat, .venv и model\\ не трогаются."""
    root, zips = tmp_path / "каталог с пробелом", tmp_path / "zips"
    root.mkdir(); zips.mkdir()
    (root / "update.ps1").write_bytes((ROOT / "update.ps1").read_bytes())
    _fake_level_zip(zips / "level_service_v2.1.36.zip", "2.1.36")

    code, out = _run_update(root, zips, "-Components", "level")                    # без подтверждения — отказ, ничего не поставлено
    assert code == 1 and "-Yes" in out and not (root / "level_service").exists(), out

    code, out = _run_update(root, zips, "-Components", "level", "-Yes")            # подтвердили: файлы + setup.bat
    assert code == 0, out
    assert (root / "level_service" / "seg_model.py").is_file() and (root / "level_service" / ".venv" / "Scripts" / "python.exe").is_file(), out
    assert (root / "level_service" / "VERSION").read_text().strip() == "2.1.36"

    (root / "level_service" / "model").mkdir()
    (root / "level_service" / "model" / "best.pt").write_bytes(b"x" * 10)           # загруженная модель обновление не затирает
    (zips / "level_service_v2.1.36.zip").unlink()
    _fake_level_zip(zips / "level_service_v2.1.37.zip", "2.1.37")
    code, out = _run_update(root, zips, "-Components", "level")                    # уже стоит — подтверждение не нужно
    assert code == 0 and "2.1.36 → 2.1.37" in out, out
    assert (root / "level_service" / "model" / "best.pt").read_bytes() == b"x" * 10 and (root / "level_service" / ".venv" / "Scripts" / "python.exe").is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows batch entry point")
def test_build_wrapper_forwards_nopush_and_exit_code(tmp_path):
    checkout = tmp_path / "build checkout"
    tools = checkout / "build_tools"
    tools.mkdir(parents=True)
    (checkout / "build.bat").write_bytes((ROOT / "build.bat").read_bytes())
    (tools / "build.bat").write_text('@if /i "%~1"=="nopush" exit /b 17\n@exit /b 1\n', encoding="ascii")
    result = subprocess.run(["cmd.exe", "/d", "/c", "call", str(checkout / "build.bat"), "nopush"],
                            cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 17, result.stderr + result.stdout


def test_build_and_release_scripts_ship_level_service():
    """build.bat собирает архив level_service (по его версии) и кладёт UpdaterLevel в бандл; release.bat выкладывает ровно то, что build.bat записал
    в dist\\release_files.txt (частичный релиз: только изменившиеся компоненты + components.json)."""
    build = (ROOT / "build_tools" / "build.bat").read_text(encoding="utf-8", errors="replace")
    rel = (ROOT / "build_tools" / "release.bat").read_text(encoding="utf-8", errors="replace")
    assert r'set "PATH=%CD%\.venv\Scripts;%PATH%"' in build
    assert r'".venv\Scripts\python.exe" build_tools\scripts\make_manifest.py --plan' in build
    assert "dist\\level_service_v%VER_level%.zip" in build and "UpdaterLevel.bat" in build and "UpdaterLevel.ps1" in build
    for z, ver in (("web_MVS", "main"), ("cv_service", "cv"), ("video_service", "video"), ("motion_service", "motion"), ("level_service", "level"), ("voice_service", "voice")):
        assert "dist\\%s_v%%VER_%s%%.zip" % (z, ver) in build, "архив назван по версии компонента: " + z
    assert "make_manifest.py --write-versions" in build and "make_manifest.py --dist dist" in build, "версии сервисов и манифест — из make_manifest"
    assert "make_manifest.py --plan" in build and 'if "%BUILD_main%"=="0"' in build, "приложение не менялось — PyInstaller не запускается"
    assert 'copy /Y VERSION "' not in build.replace('copy /Y VERSION "dist', ""), "версия сервисов больше не копируется из главного VERSION"
    assert "scripts\\stage_release.py" in rel and "--publish-tag" in rel, "release.bat вызывает издатель для проверенного списка сборки"
    assert "%ZIP" not in rel, "жёсткого списка из пяти архивов больше нет"
    for f in ("UpdaterLevel.bat", "UpdaterLevel.ps1"):
        assert (ROOT / f).is_file()
    ps1 = (ROOT / "UpdaterLevel.ps1").read_text(encoding="ascii")
    assert "level_service*.zip" in ps1 and "seg_model.py" in ps1 and "motion_engine" not in ps1
    assert "UpdaterVoice.bat" in build and "UpdaterVoice.ps1" in build
    voice = (ROOT / "UpdaterVoice.ps1").read_text(encoding="ascii")
    assert "voice_service*.zip" in voice and "cls_model.py" in voice and "components.voice" in voice and "seg_model" not in voice
    assert (ROOT / "voice_service" / "cls_model.py").is_file(), "маркер установленного voice_service"
