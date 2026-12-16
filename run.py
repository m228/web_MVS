"""Точка входа для собранного бандла (PyInstaller).

В exe нет CLI `uvicorn`, поэтому поднимаем сервер программно. Перед импортом
приложения переходим в каталог бандла (BUNDLE_DIR), потому что app.py ссылается
на ассеты относительными путями (`page/static`, `page/index.html`). Пользовательские
данные при этом пишутся в DATA_DIR абсолютными путями (см. paths.py), а не в CWD.

Запуск из исходников тоже работает (`python run.py`), но в обычной разработке
удобнее `uvicorn app:app --reload`.
"""
import os
import sys
import webbrowser

import uvicorn

from paths import BUNDLE_DIR, DATA_DIR, read_version

HOST = "0.0.0.0"
PORT = 8000


class _Tee:
    """Пишет одновременно в несколько потоков (консоль + файл)."""
    def __init__(self, *streams):
        self._streams = streams

    def write(self, data):
        for s in self._streams:
            try:
                s.write(data)
            except Exception:
                pass

    def flush(self):
        for s in self._streams:
            try:
                s.flush()
            except Exception:
                pass


def run_diag():
    """Прогон диагностики В ТОМ ЖЕ frozen-окружении, что и приложение.
    Запуск: MaxVision.exe --diag  (или env WEB_MVS_DIAG=1). Вывод дублируется в
    diag_output.txt рядом с exe — этот файл удобно прислать."""
    os.chdir(BUNDLE_DIR)
    out_path = DATA_DIR / "diag_output.txt"
    f = None
    orig = sys.stdout
    try:
        f = open(out_path, "w", encoding="utf-8")
        sys.stdout = _Tee(orig, f)
    except Exception:
        f = None
    try:
        import diag
        diag.main()
    except SystemExit:
        pass
    except Exception:
        import traceback
        traceback.print_exc()
    finally:
        sys.stdout = orig
        if f is not None:
            f.close()
    print(f"\nДиагностика сохранена в: {out_path}")
    try:
        input("Нажми Enter, чтобы закрыть окно...")
    except Exception:
        pass


def _warmup():
    """Построить список камер в ГЛАВНОМ потоке ДО старта uvicorn (frozen: 0 камер).

    ВАЖНО (2026-08-30): раньше здесь создавался ОТДЕЛЬНЫЙ временный Harvester с
    update()+reset() «для прогрева». Оказалось, что reset() Hikrobot-продюсера портит
    его на ВЕСЬ процесс — после этого manager.load_driver в том же процессе перечисляет
    0 камер, хотя diag (отдельный процесс, без этого reset) находит камеру ОДНИМ enum.
    Поэтому временный Harvester убран: делаем РОВНО ОДИН enum через manager (как diag
    STAGE 1 — свежий Harvester, один update), и список сохраняется (фикс load_driver
    не даёт рабочим потокам uvicorn его затереть)."""
    try:
        import threading as _th
        from logger import log_event as _le
        from camera_core import manager as _cam
        _cam.load_driver()
        _cam.scan_cams()
        _le("run.warmup", "Camera manager прогрет в главном потоке (один enum, как diag)",
            "info", {"thread": _th.current_thread().name, "cams": len(_cam.cam_online)})
    except Exception as exc:
        try:
            from logger import log_event as _le
            _le("run.warmup", "Прогрев camera manager не выполнен", "warn", {"error": str(exc)})
        except Exception:
            pass


def run_net_diag():
    """Диагностика связи с приёмником мониторинга: MaxVision.exe --net-diag (или NetDiag.bat). Отчёт — net_diag_<время>.txt рядом с exe."""
    os.chdir(BUNDLE_DIR)
    code = 1
    try:
        import net_diag
        code = net_diag.main([a for a in sys.argv[1:] if a != "--net-diag"])
    except SystemExit:
        pass
    except Exception:
        import traceback
        traceback.print_exc()
    try:
        input("Нажми Enter, чтобы закрыть окно...")
    except Exception:
        pass
    sys.exit(code)


def main():
    from data_layout import installation_lock
    if ((DATA_DIR / ".maxvision-update-rollback/pending.json").exists()
            and os.path.normcase(os.environ.get("MV_UPDATE_TRIAL", "")) != os.path.normcase(str(DATA_DIR))):
        sys.exit("Обновление прервано. Запустите update.bat для возврата программы.")
    with installation_lock(DATA_DIR, False):
        _run()


def _run():
    from data_layout import PENDING
    if (DATA_DIR / PENDING).exists():
        sys.exit("Запустите DataMaintenance.bat и завершите перенос данных.")

    # дочерний процесс сканера камер (scan_service.grab_command): один кадр и выход — до журналов, камер и сервера
    if "--scan-grab" in sys.argv:
        import scan_grab
        sys.exit(scan_grab.main())
    if "--net-diag" in sys.argv:
        run_net_diag()
        return
    if "--diag" in sys.argv or os.environ.get("WEB_MVS_DIAG"):
        run_diag()
        return
    # собранный exe запускается надзирателем: приложение живёт в дочернем процессе, упало/зависло — поднимаем (crash_guard)
    import crash_guard
    if crash_guard.should_supervise(sys.argv[1:], os.environ, bool(getattr(sys, "frozen", False))):
        sys.exit(crash_guard.run(DATA_DIR, PORT, sys.argv[1:], read_version()))
    # The first upgrade still runs the previously installed updater. Preserve
    # the existing configuration before importing the application or saving defaults.
    if getattr(sys, "frozen", False):
        import config_vault
        try:
            config_vault.archive(DATA_DIR)
        except (OSError, ValueError, RuntimeError) as exc:
            print("Не удалось сохранить отдельную копию настроек:", exc, flush=True)
    crash_guard.init_child()
    # ассеты (page/) ищутся относительно CWD -> переходим в каталог бандла
    os.chdir(BUNDLE_DIR)
    # собранный exe: консоль без QuickEdit (клик по окну не замораживает сервер) + журнал на диске logs\app.log и crash.log;
    # раньше при падении текст ошибки исчезал вместе с окном консоли (см. console_guard). Включаем до прогрева — он ходит в драйвер камер
    if getattr(sys, "frozen", False):
        import console_guard
        console_guard.install(DATA_DIR, read_version())
    # журнал событий приложения на диске (logs\events.log): память держит лишь 1000 последних и теряет их при перезапуске
    import logger
    logger.enable_file(DATA_DIR / "logs" / "events.log")
    logger.log_event("run", "Запуск MaxVision %s" % read_version(), "info", {"pid": os.getpid()})
    # прогрев продюсера в главном потоке до uvicorn — иначе в exe рабочие потоки
    # видят 0 камер (см. _warmup)
    _warmup()
    print(f"MaxVision {read_version()} -> http://localhost:{PORT}")
    # автостарт цикла: если галочка включена — открываем ВКЛАДКУ МИКРОСКОПА даже при
    # --no-browser (страница сама подключит камеру и включит «Автомат», см. microscope.js),
    # т.к. GigE-камера стримит только при открытой странице.
    cycle_autostart = False
    multi_autostart = False
    try:
        import plate_config
        _cfg = plate_config.load()
        cycle_autostart = bool(_cfg.get("cycle_autostart", False))
        multi_autostart = bool(_cfg.get("multi_autostart", False))
    except Exception:
        cycle_autostart = False
        multi_autostart = False
    no_browser = "--no-browser" in sys.argv or bool(os.environ.get("WEB_MVS_NO_BROWSER"))
    # --no-open: вообще ничего не открывать (даже при автостарте): так перезапускает update.ps1 по кнопке «Обновить» —
    # страницу перезагрузит та вкладка, с которой нажали, а вторая вкладка не нужна
    no_open = "--no-open" in sys.argv
    # --no-browser: автозапуск при входе в Windows (задача планировщика, см. autostart.py)
    # не должен открывать окно каждый раз — КРОМЕ случая автостарта цикла.
    if no_open:
        pass
    elif cycle_autostart:
        try:
            webbrowser.open(f"http://localhost:{PORT}/microscope")
        except Exception:
            pass
    elif multi_autostart:
        # то же для мультипросмотра: страница сама восстановит раскладку и подключит камеры
        try:
            webbrowser.open(f"http://localhost:{PORT}/multi")
        except Exception:
            pass
    elif not no_browser:
        try:
            webbrowser.open(f"http://localhost:{PORT}")
        except Exception:
            pass
    # ws="none": WebSocket не используем (стрим через MJPEG/HTTP) -> не грузим websockets,
    # заодно уходит DeprecationWarning от uvicorn+websockets 14+
    uvicorn.run("app:app", host=HOST, port=PORT, log_level="info", ws="none")


if __name__ == "__main__":
    main()
