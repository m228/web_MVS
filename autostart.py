"""Автозапуск приложения вместе с Windows — через Планировщик задач.

Почему планировщик, а НЕ реестр (`HKCU\\...\\Run`) и не папка «Автозагрузка»:
exe собран с манифестом requireAdministrator (uac_admin=True в web_MVS.spec).
Автозапуск такого exe обычными способами при каждом входе даёт UAC-запрос (или
молча не стартует вовсе). Задача планировщика с «наивысшими правами» (/RL HIGHEST)
поднимает elevated-процесс без запроса.

Триггер — ONLOGON (вход пользователя), а не ONSTART: это десктопное приложение,
ему нужна пользовательская сессия.

Работает только в собранной поставке (frozen): из исходников автозапускать нечего,
sys.executable — это python.exe. По образцу net_tools.py: subprocess со списком
аргументов, без окна консоли.
"""
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from xml.sax.saxutils import escape, unescape

from logger import log_event

# имя задачи в планировщике (оно же путь /TN); под прежним именем задача живёт на ПК, обновлённых с версий до переименования
TASK_NAME = "MaxVision"
OLD_TASK_NAME = "web_MVS"
# основной exe и копия под прежним именем (лежат рядом, содержимое одно)
EXE_NAME, OLD_EXE_NAME = "MaxVision.exe", "web_MVS.exe"
# перенос на новое имя — не раньше, чем апдейтер перестанет следить за новой версией и откатывать её (update.ps1: 90 с + 2×45 с)
MIGRATE_DELAY_S = 300
# флаг для run.py: не открывать браузер при автозапуске (иначе окно на каждый вход)
NO_BROWSER_FLAG = "--no-browser"

# чтобы не мигало окно консоли при запуске schtasks из GUI-процесса
_CREATE_NO_WINDOW = 0x08000000


def _decode(raw):
    """Вывод schtasks в кодировке консоли (на русской Windows — cp866), не UTF-8."""
    if not raw:
        return ""
    for encoding in ("utf-8", "cp866", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", "replace")


def _run(args, timeout=20):
    try:
        result = subprocess.run(
            args, capture_output=True, timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
        return result.returncode, _decode(result.stdout).strip(), _decode(result.stderr).strip()
    except FileNotFoundError:
        return 1, "", "schtasks не найден (не Windows?)"
    except subprocess.TimeoutExpired:
        return 1, "", f"schtasks превысил таймаут ({timeout} c)"
    except Exception as exc:
        return 1, "", str(exc)


def _is_frozen():
    return bool(getattr(sys, "frozen", False))


def app_exe():
    """Exe, который должна запускать задача: MaxVision.exe рядом с текущим, а если его нет — текущий."""
    new = Path(sys.executable).with_name(EXE_NAME)
    return str(new) if new.is_file() else sys.executable


def app_command():
    """Команда автозапуска: путь к exe + флаг «без браузера»."""
    return f'"{app_exe()}" {NO_BROWSER_FLAG}'


def _exists(name):
    return _run(["schtasks", "/Query", "/TN", name])[0] == 0


def _task_name():
    """Имя существующей задачи автозапуска (новое, иначе прежнее) или None."""
    for name in (TASK_NAME, OLD_TASK_NAME):
        if _exists(name):
            return name
    return None


def _task_command(name):
    """Команда, прописанная в существующей задаче (или None).

    Читаем XML (`/XML`), а не текстовый вывод: текстовый локализован, а в XML
    команда всегда лежит в теге <Command> независимо от языка Windows.
    """
    code, out, _ = _run(["schtasks", "/Query", "/TN", name, "/XML"])
    if code != 0 or not out:
        return None
    match = re.search(r"<Command>(.*?)</Command>", out, re.DOTALL)
    if not match:
        return None
    command = match.group(1).strip()
    args = re.search(r"<Arguments>(.*?)</Arguments>", out, re.DOTALL)
    return f'"{command}" {args.group(1).strip()}' if args else f'"{command}"'


def status():
    """Есть ли задача автозапуска и указывает ли она на текущий exe."""
    if not _is_frozen():
        return {"available": False, "enabled": False, "reason": "not_frozen",
                "hint": "автозапуск доступен только в собранной версии программы"}

    name, err = None, ""
    for candidate in (TASK_NAME, OLD_TASK_NAME):
        code, _, error = _run(["schtasks", "/Query", "/TN", candidate])
        if code == 0:
            name = candidate
            break
        err = err or error
    data = {"available": True, "enabled": name is not None, "task": name or TASK_NAME,
            "command": app_command()}

    if name:
        current = _task_command(name)
        data["task_command"] = current
        # папку приложения могли перенести — задача осталась со старым путём.
        # Лечится повторным включением галочки, поэтому просто предупреждаем.
        # Оба имени exe из этой папки — свои: до переноса задача запускает копию под прежним именем.
        own = {str(Path(sys.executable).with_name(n)).lower() for n in (EXE_NAME, OLD_EXE_NAME)}
        own.add(sys.executable.lower())
        if current and not any(path in current.lower() for path in own):
            data["stale_path"] = True
            data["hint"] = "задача указывает на другой путь — включите галочку заново"
    elif err:
        data["error"] = None if "cannot find" in err.lower() or "не найден" in err.lower() else err

    return data


# schtasks /Create ставит задаче «остановить, если работает дольше 3 дней» и не запускает/гасит её от батареи (ИБП) —
# приложение должно работать постоянно. Выводит fixed / ok.
_SETTINGS_PS = (
    "$ErrorActionPreference='Stop';"
    "$t=Get-ScheduledTask -TaskName '%s';"
    "$s=$t.Settings;"
    "if($s.ExecutionTimeLimit -eq 'PT0S' -and -not $s.DisallowStartIfOnBatteries -and -not $s.StopIfGoingOnBatteries){'ok'}"
    "else{$s.ExecutionTimeLimit='PT0S';$s.DisallowStartIfOnBatteries=$false;$s.StopIfGoingOnBatteries=$false;"
    "Set-ScheduledTask -InputObject $t|Out-Null;'fixed'}"
)


def ensure_settings():
    """Снять у существующей задачи автозапуска ограничения Windows по умолчанию. Нет задачи / из исходников — ничего."""
    if not _is_frozen():
        return False
    name = _task_name()
    if name is None:
        return False
    code, out, err = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SETTINGS_PS % name], timeout=60)
    if code != 0:
        log_event("autostart.settings", "Не удалось снять ограничение времени работы у задачи автозапуска", "warn",
                  {"error": err or out})
        return False
    if out.strip().endswith("fixed"):
        log_event("autostart.settings", "У задачи автозапуска снято ограничение «остановить через 3 дня»", "success")
    return True


def enable():
    """Создать (или пересоздать) задачу автозапуска при входе в Windows."""
    if not _is_frozen():
        log_event("autostart.enable", "Автозапуск недоступен: программа запущена из исходников", "warn")
        return {"ok": False, "available": False, "reason": "not_frozen",
                "error": "автозапуск доступен только в собранной версии программы"}

    code, out, err = _run([
        "schtasks", "/Create",
        "/TN", TASK_NAME,
        "/TR", app_command(),
        "/SC", "ONLOGON",
        "/RL", "HIGHEST",
        "/F",
    ])
    if code != 0:
        log_event("autostart.enable", "Не удалось включить автозапуск", "error",
                  {"error": err or out, "command": app_command()})
        return {"ok": False, "error": err or out or "не удалось создать задачу"}

    if _exists(OLD_TASK_NAME):                       # иначе при входе программа запускалась бы дважды
        _run(["schtasks", "/Delete", "/TN", OLD_TASK_NAME, "/F"])
    ensure_settings()
    log_event("autostart.enable", "Автозапуск при входе в Windows включён", "success",
              {"task": TASK_NAME, "command": app_command()})
    return {"ok": True, "enabled": True, "task": TASK_NAME, "command": app_command()}


def disable():
    """Удалить задачу автозапуска."""
    if not _is_frozen():
        return {"ok": False, "available": False, "reason": "not_frozen"}

    names = [n for n in (TASK_NAME, OLD_TASK_NAME) if _exists(n)] or [TASK_NAME]
    for name in names:
        code, out, err = _run(["schtasks", "/Delete", "/TN", name, "/F"])
        if code != 0:
            log_event("autostart.disable", "Не удалось выключить автозапуск", "error",
                      {"error": err or out, "task": name})
            return {"ok": False, "error": err or out or "не удалось удалить задачу"}

    log_event("autostart.disable", "Автозапуск при входе в Windows выключен", "success",
              {"task": ", ".join(names)})
    return {"ok": True, "enabled": False}


# ---------- переезд на имя MaxVision (после обновления с версии, где exe назывался web_MVS.exe) ----------

def _ps_quote(value):
    return str(value).replace("'", "''")


# Правила брандмауэра привязаны к пути exe: без копии разрешений страницу с других ПК и приём кадров под новым именем Windows
# могла бы закрыть. Копируются только уже существующие РАЗРЕШАЮЩИЕ входящие правила прежнего exe — шире, чем было, не становится.
_FIREWALL_PS = (
    "$ErrorActionPreference='Stop';"
    "if(@(Get-NetFirewallApplicationFilter -Program '{new_exe}' -ErrorAction SilentlyContinue).Count){{'has';exit}}"
    "$n=0;"
    "foreach($f in @(Get-NetFirewallApplicationFilter -Program '{old_exe}' -ErrorAction SilentlyContinue)){{"
    "$r=$f|Get-NetFirewallRule;"
    "if($r.Direction -ne 'Inbound' -or $r.Action -ne 'Allow' -or $r.Enabled -ne 'True'){{continue}}"
    "$p=$r|Get-NetFirewallPortFilter;$a=$r|Get-NetFirewallAddressFilter;"
    "$k=@{{DisplayName='MaxVision';Direction='Inbound';Action='Allow';Program='{new_exe}';Profile=$r.Profile;"
    "Protocol=$p.Protocol;RemoteAddress=$a.RemoteAddress}};"
    "if($p.Protocol -in 'TCP','UDP'){{$k.LocalPort=$p.LocalPort}}"
    "New-NetFirewallRule @k|Out-Null;$n++}}"
    "$n"
)


def move_task(old_exe, new_exe, old_name=OLD_TASK_NAME, new_name=TASK_NAME):
    """Пересоздать задачу old_name под именем new_name: те же триггер, права, аргументы и настройки, меняется только путь к exe.
    Прежняя удаляется ПОСЛЕ того, как новая создана. 'none' — задачи нет; 'disabled' — выключена человеком; 'foreign' — запускает
    exe из другой папки (их не трогаем); 'moved' — перенесена; 'error: …' — не вышло, прежняя на месте.
    Через XML schtasks, а не Get-ScheduledTask: тот на части ПК задач в корне планировщика не видит."""
    code, xml, _ = _run(["schtasks", "/Query", "/TN", old_name, "/XML"])
    if code != 0 or not xml:
        return "none"
    settings = re.search(r"<Settings>(.*?)</Settings>", xml, re.DOTALL)
    if settings and re.search(r"<Enabled>\s*false\s*</Enabled>", settings.group(1)):
        return "disabled"
    commands = re.findall(r"<Command>(.*?)</Command>", xml, re.DOTALL)
    if len(commands) != 1:
        return "foreign"
    current = unescape(commands[0], {"&quot;": '"', "&apos;": "'"}).strip().strip('"')
    if current.lower() not in (str(old_exe).lower(), str(new_exe).lower()):
        return "foreign"
    xml = xml.replace("<Command>%s</Command>" % commands[0], "<Command>%s</Command>" % escape('"%s"' % new_exe))
    xml = re.sub(r"<URI>.*?</URI>", lambda m: "<URI>\\%s</URI>" % new_name, xml, flags=re.DOTALL)
    # schtasks читает файл в UTF-16, как и объявлено в самом XML
    handle, name = tempfile.mkstemp(suffix=".xml")
    os.close(handle)
    try:
        Path(name).write_text(xml, encoding="utf-16")
        code, out, err = _run(["schtasks", "/Create", "/TN", new_name, "/XML", name, "/F"])
    finally:
        os.unlink(name)
    if code != 0:
        return "error: " + (err or out or "не удалось создать задачу")
    code, out, err = _run(["schtasks", "/Delete", "/TN", old_name, "/F"])
    if code != 0:
        _run(["schtasks", "/Delete", "/TN", new_name, "/F"])      # две задачи — два запуска при входе: оставляем прежнюю
        return "error: " + (err or out or "не удалось удалить прежнюю задачу")
    return "moved"


def migrate(steps=("firewall", "task")):
    """Перевести разрешения брандмауэра и автозапуск с web_MVS.exe на MaxVision.exe. Повторный вызов ничего не меняет."""
    if not _is_frozen():
        return None
    folder = Path(sys.executable).parent
    new_exe, old_exe = folder / EXE_NAME, folder / OLD_EXE_NAME
    if not new_exe.is_file():
        return None
    result = {}
    if "firewall" in steps:
        script = _FIREWALL_PS.format(old_exe=_ps_quote(old_exe), new_exe=_ps_quote(new_exe))
        code, out, err = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=90)
        if code != 0:
            log_event("autostart.rename", "Не удалось повторить разрешения брандмауэра для MaxVision.exe", "warn", {"error": err or out})
            result["firewall"] = None
        else:
            result["firewall"] = out.strip().splitlines()[-1] if out.strip() else ""
            if result["firewall"].isdigit() and int(result["firewall"]):
                log_event("autostart.rename", "Разрешения брандмауэра повторены для MaxVision.exe", "info",
                          {"rules": int(result["firewall"])})
    if "task" in steps:
        result["task"] = move_task(old_exe, new_exe)
        if result["task"] == "moved":
            log_event("autostart.rename", "Автозапуск переведён на MaxVision.exe", "success", {"command": str(new_exe)})
            ensure_settings()
        elif result["task"].startswith("error"):
            log_event("autostart.rename", "Не удалось перенести задачу автозапуска на MaxVision.exe", "warn", {"error": result["task"]})
    return result


def migrate_later(delay=MIGRATE_DELAY_S):
    """Перенос из фоновых потоков. Брандмауэр — сразу: разрешения нужны до первого запуска под новым именем. Задача автозапуска —
    после конца слежения апдейтера: до этого прежняя должна остаться на случай отката."""
    if not _is_frozen():
        return None
    threading.Thread(target=migrate, args=(("firewall",),), name="firewall-rename", daemon=True).start()
    timer = threading.Timer(delay, migrate, args=(("task",),))
    timer.daemon = True
    timer.name = "autostart-rename"
    timer.start()
    return timer
