"""Interactive DataMaintenance commands. No background changes or unattended cleanup."""
import hashlib
import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import config_vault as vault
import data_maintenance as dm
import maintenance_ops as ops
from data_layout import MARKER, PENDING, location

NAMES = ("Выход", "Создать резервную копию", "Восстановить из копии на выбранную дату",
         "Перейти на новые пути", "Вернуться на прежние пути с текущими данными",
         "Настройки и отдельное хранилище конфигураций", "Проверить данные и сервисы",
         "Управление резервными копиями", "Журнал операций")
SERVICES = {"cv": "Анализ кристаллов", "motion": "Движение", "voice": "Звук",
            "video": "Видео", "level": "Уровень"}


def ask(text):
    return input(text + " > ").strip().strip('"')


def yes(text):
    return ask(text + " [Да / Enter — отмена]").casefold() in ("да", "д", "yes", "y")


def select(options, text="Номер или Enter для отмены"):
    value = ask(text)
    if value.isdecimal() and 1 <= int(value) <= len(options):
        return options[int(value)-1]
    return None


def when(path):
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%d.%m.%Y %H:%M:%S")


def copies(root):
    folder = ops.store(root)
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if p.name.startswith(("Safety-", "MaxVision-"))
                   and not p.name.endswith(".partial") and p.is_dir() and (p/dm.META).is_file()),
                  key=lambda p: p.stat().st_mtime, reverse=True)


def header(root):
    print("\nMAX.VISION   /   DataMaintenance   /  ", os.environ.get("COMPUTERNAME", "ПК"))
    version = next((p.read_text("utf-8-sig").strip() for p in (root/"_internal/VERSION",root/"VERSION") if p.is_file()), "—")
    print("Установка:", root, "| версия:",version)
    print("Пути:", "новые" if ops.modern(root) else "прежние", " | свободно:", dm.volume(shutil.disk_usage(root).free))
    try:
        print("Настройки:", vault.vault(root))
        items = copies(root)
        print("Копии:", ops.store(root), " | последняя:", when(items[0]) if items else "нет")
    except (OSError, ValueError) as e:
        print("Хранилище недоступно:", e)
    pending = (root/PENDING).exists()
    if pending:
        print("Операция прервана. До завершения или отката запуск заблокирован.")
        print("3. Продолжить операцию\n4. Отменить прерванную операцию (новый журнал)\n8. Журнал операций")
    else:
        for i in range(1,9):
            print(f"{i}. {NAMES[i]}")
    print("0. Выход")
    return pending


def choose_store(root, key):
    old = vault.settings(root)
    path = ask("Папка вне установки (Enter — отмена)")
    if not path:
        return
    folder = vault.external(root, Path(path))
    if key == "configs":
        folder = vault.namespace(root,folder)
    folder.mkdir(parents=True, exist_ok=True)
    if folder.drive.lower() == root.drive.lower():
        print("Тот же диск. Такая копия не защитит от его отказа.")
    if not yes(f"Хранить здесь: {folder}?"):
        return
    if key == "configs":
        prior = vault.vault(root)
        vault.archive(root, folder)
        if prior != folder and prior.is_dir():
            for f in prior.glob("plate_config_*.json"):
                if not f.is_symlink() and f.is_file():
                    if hashlib.sha256(f.read_bytes()).hexdigest() == f.stem.split("_")[-1]:
                        vault.preserve(folder, f.read_bytes(), datetime.strptime(f.name[13:35],"%Y%m%d_%H%M%S_%f"))
    dm.atom(root/vault.SETTINGS, {**old, key: str(folder)})
    print("Путь сохранён. Старые копии не удалялись.")


def backup(root, report):
    print("1. Полная   2. Основные данные   3. Выбрать вручную")
    kind = ask("Состав (Enter — полная)") or "1"
    if kind not in ("1","2","3"):
        return
    skip = set()
    for title, keys in ops.GROUPS.items():
        if kind == "2" or (kind == "3" and yes("Исключить: " + title + "?")):
            skip.update(keys)
    print("Исключено:", ", ".join(sorted(skip)) or "ничего")
    dest = ask(f"Папка (Enter — {ops.store(root)})")
    base = Path(dest).resolve() if dest else ops.store(root)
    report.stage = "Создание резервной копии"
    p = ops.save(root, skip, dest=base/("MaxVision-"+ops.stamp()), report=report)
    report.lines.append("Копия создана и проверена: "+p.name)
    print("Копия создана и проверена:", p)


def choose_copy(root):
    items = copies(root)
    for i, folder in enumerate(items,1):
        print(f"{i}. {when(folder)}  {folder.name}")
    print("П. Указать путь к другой копии с snapshot.json")
    value = ask("Номер, П или Enter для отмены")
    if value.lower() in ("п","p"):
        path = ask("Папка копии")
        return Path(path).resolve() if path else None
    if value.isdecimal() and 1 <= int(value) <= len(items):
        return items[int(value)-1]


def verify_info(folder, report=None):
    meta, result = dm.verify(folder, report)
    print("Проверено:", folder)
    print("Объём:",dm.volume(ops.size(folder/"files",meta["files"])), "| баз:", len(result[0]))
    print("Пути:", "новые" if meta["modern"] else "прежние")
    print("Не входят в копию:", ", ".join(meta.get("skip",[])) or "нет исключений")
    return meta


def manage(root, report):
    print("1. Проверить копию   2. Скопировать   3. Восстановить")
    print("4. Удалить выбранную копию   5. Выбрать папку резервных копий")
    action = ask("Действие")
    if action == "5":
        choose_store(root,"snapshots")
        return
    if action not in ("1", "2", "3", "4"):
        return
    folder = choose_copy(root)
    if not folder:
        return
    meta = verify_info(folder, report)
    if action == "2":
        base = ask("Папка назначения")
        if not base:
            return
        dest = vault.external(root,Path(base))/folder.name
        if folder.resolve() in dest.parents or dest.exists():
            raise ValueError("Выберите отдельную папку")
        temp = dest.with_name(dest.name+".partial")
        temp.mkdir(parents=True)
        dm.copy_files(folder/"files",temp/"files",meta["files"])
        dm.atom(temp/dm.META,meta)
        dm.verify(temp)
        temp.rename(dest)
        print("Готово:",dest)
    if action == "3":
        return folder
    if action == "4":
        if folder not in copies(root):
            raise ValueError("Внешние копии защищены от удаления.")
        others = [p for p in copies(root) if p != folder]
        if not any(full_verified(p) for p in others):
            raise ValueError("Нет другой проверенной полной копии. Удаление запрещено.")
        if ask("Для удаления введите полное имя "+folder.name) == folder.name:
            ops.discard_copy(root,folder)
            print("Удалена:",folder)


def full_verified(folder):
    try:
        meta,_ = dm.verify(folder)
        return not meta.get("skip")
    except (ValueError, KeyError, OSError):
        return False


def configs(root,report):
    print("1. Вернуть только настройки   2. Выбрать отдельную папку   3. Сохранить историю сейчас")
    action=ask("Действие")
    if action=="2":
        choose_store(root,"configs")
        return
    if action not in ("1","3"):
        return
    folder=vault.archive(root)
    print("Хранилище:",folder)
    if action=="3":
        return
    entries=[]
    for f in sorted(folder.glob("plate_config_*.json"),reverse=True):
        if not f.is_file() or f.is_symlink():
            continue
        data=f.read_bytes()
        if hashlib.sha256(data).hexdigest()!=f.stem.split("_")[-1]:
            print("Повреждённая копия пропущена:",f.name)
            continue
        try:
            obj=json.loads(data.decode("utf-8-sig"))
            date=datetime.strptime(f.name[13:28],"%Y%m%d_%H%M%S")
        except ValueError:
            continue
        if isinstance(obj,dict) and obj:
            entries.append(f)
            print(f"{len(entries)}. {date:%d.%m.%Y %H:%M:%S}   {len(data)} байт   {f.stem[-8:]}")
    if not entries:
        print("Нет пригодных сохранённых настроек.")
        return
    f=select(entries)
    if not f:
        return
    data=f.read_bytes()
    if hashlib.sha256(data).hexdigest()!=f.stem.split("_")[-1]:
        raise ValueError("Выбранная версия изменилась")
    path=location(root,"plate_config.json")
    try:
        current=json.loads(path.read_text("utf-8-sig")) if path.is_file() else {}
    except ValueError:
        current={}
    if not isinstance(current,dict):
        current={}
    obj=json.loads(data.decode("utf-8-sig"))
    print("Изменятся разделы:",", ".join(sorted(k for k in current.keys()|obj.keys() if k not in current or k not in obj or current[k]!=obj[k])) or "нет")
    if current.keys()-obj.keys() or (path.exists() and len(data)*2<path.stat().st_size):
        print("ВНИМАНИЕ: в выбранной версии меньше данных.")
    if yes("Вернуть только настройки, сохраняя текущие базы и пробы?"):
        return ops.switch(root,report,config=data)


def service_status(root):
    """Probe only local HTTP endpoints. Never follow redirects or send credentials."""
    from http.client import HTTPConnection, HTTPException
    from urllib.parse import urlsplit
    path = location(root,"plate_config.json")
    try:
        cfg = json.loads(path.read_text("utf-8-sig")) if path.is_file() else {}
    except (OSError,ValueError):
        return ["Не удалось прочитать конфигурацию сервисов"]
    states = []
    for key,default in dict(cv=8765,video=8767,motion=8768,level=8770,voice=18775).items():
        if not (root/(key+"_service")).is_dir():
            continue
        try:
            section = cfg.get(key) or {}
            autostart = ((cfg.get("services") or {}).get(key) or {}).get("autostart",True)
            url = urlsplit(section.get("service_url") or f"http://127.0.0.1:{default}")
            if url.scheme != "http" or url.hostname not in ("localhost","127.0.0.1","::1") or url.username:
                states.append(key+": удалённый или нестандартный адрес, запрос пропущен")
                continue
            if not autostart or key=="cv" and not section.get("enabled"):
                states.append(key+": отключён в настройках")
            conn = HTTPConnection("127.0.0.1" if url.hostname=="localhost" else url.hostname,url.port or default,timeout=1)
            try:
                conn.request("GET","/health")
                states.append(f"{key}: /health HTTP {conn.getresponse().status}")
            finally:
                conn.close()
        except (ValueError,TypeError,AttributeError,OSError,HTTPException):
            states.append(key+": нет ответа /health или ошибка настроек")
    return states


def diagnostics(root,report):
    modern=ops.modern(root)
    inventory=dm.inventory(root,modern)
    dm.inspect(root,modern,inventory,report)
    for name in ("MaxVision.exe","update.ps1","DataMaintenance.exe"):
        print(name, "есть" if (root/name).is_file() else "отсутствует")
    for key,label in SERVICES.items():
        folder=root/(key+"_service")
        required=["server.py",".venv/Scripts/python.exe"]
        missing=[s for s in required if not (folder/s).is_file()]
        state="файлы найдены" if not missing else ("нет "+", ".join(missing) if folder.is_dir() else "не установлен")
        if key in ("cv","voice","level"):
            state+=" | моделей PT: "+str(len(list((folder/"model").glob("*.pt"))))
        report.lines.append(label+" — "+state)
        print(key,label,"—",state)
    print("До остановки процессов:")
    for line in report.health:
        print(line)
        report.lines.append(line)
    print("Ответ HTTP не подтверждает загрузку модели. После ремонта проверьте запуск в MaxVision.")
    key=ask("Код сервиса для восстановления через update.ps1 или Enter для выхода").lower()
    if key in SERVICES and yes("Проверить копию и переустановить "+SERVICES[key]+"?"):
        updater=dm.checked(root,"update.ps1")
        if not updater.is_file():
            raise ValueError("Не найден update.ps1")
        if any(dm.inventory(root,modern).values()):
            ops.save(root,protected=True)
        report.stage="Обновление сервиса "+key
        subprocess.run([str(Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"),
                        "-NoProfile","-ExecutionPolicy","Bypass","-File",str(updater),"-Root",str(root),
                        "-Components",key,"-NoRestart","-Force"],cwd=root,check=True,
                       env={**os.environ, "MV_MAINTENANCE_REPAIR": str(root)})
        if any(not (root/(key+"_service")/name).is_file() for name in required):
            raise RuntimeError("Установка неполная. Проверьте update.log")
        print("Файлы сервиса установлены. Проверьте запуск в MaxVision.")


def logs(root):
    items=sorted(dm.checked(root,"reports").glob("DataMaintenance_*.txt"),reverse=True)
    for i,p in enumerate(items,1):
        print(i,when(p),p.name)
    if items:
        p=select(items)
        if p:
            dm.safe(p)
            print(p.read_text("utf-8-sig"))
    else:
        print("Журнал пока пуст.")


def dispatch(root, choice, report):
    report.operation=NAMES[int(choice)]
    report.stage=report.operation
    if (root/PENDING).exists():
        return ops.recover(root,report,undo=choice=="4")
    if choice=="1":
        backup(root,report)
    elif choice in ("2","7"):
        folder=choose_copy(root) if choice=="2" else manage(root, report)
        if folder:
            report.operation=NAMES[2]
            if choice == "2":
                verify_info(folder, report)
            print("Исключённые из копии данные останутся текущими.")
            if yes("Создать страховочную копию и подготовить восстановление?"):
                return ops.switch(root,report,backup=folder,confirm=lambda:yes("Применить проверенную копию?"))
    elif choice in ("3","4"):
        if (choice=="3")!=ops.modern(root):
            print("Сначала создадим страховочную копию. До подтверждения пути не изменятся.")
        return ops.switch(root,report,target=choice=="3",confirm=lambda:yes("Переключить пути?"))
    elif choice=="5":
        return configs(root,report)
    elif choice=="6":
        diagnostics(root,report)
