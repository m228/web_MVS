"""Диагностика подключения GigE-камеры (Harvesters / genicam + Hikrobot MVS).

Запуск из ИСХОДНИКОВ (в том же venv, где работает приложение):
    python diag.py

Запуск из СОБРАННОГО exe (то же frozen-окружение, что у приложения!):
    MaxVision.exe --diag
    (вывод дублируется в файл diag_output.txt рядом с exe)

Скрипт НИЧЕГО не меняет на камере — только перечисляет устройства, пробует их
открыть (create) и печатает подробности: версии, путь к .cti, наличие runtime
MVS, загрузку зависимых DLL продюсера и полный traceback падений. Цель — понять,
почему из PyCharm камеры видны, а из exe enumerate даёт 0 устройств.
"""
import os
import sys
import platform
import logging
import traceback
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")  # чтобы не падать на не-cp1251 символах
except Exception:
    pass


def line():
    print("-" * 72)


# Проба загрузки зависимых DLL продюсера через ctypes. Главная гипотеза «работает
# из PyCharm, но не из exe»: в замороженном процессе не грузится Hikrobot-рантайм
# продюсера (GenApi_*_MV / GCBase_*_MV / MvCameraControl / MvRender). Если тут
# что-то не грузится — вот и причина пустого списка устройств.
def _probe_runtime_dlls(cti_dir):
    print("== ПРОБА ЗАГРУЗКИ DLL ПРОДЮСЕРА (ctypes) ==")
    print("папка продюсера:", cti_dir)
    try:
        import ctypes
    except Exception as exc:
        print("  ctypes недоступен:", exc)
        return
    # добавим папку продюсера в поиск DLL (как это делает приложение)
    try:
        if hasattr(os, "add_dll_directory") and Path(cti_dir).is_dir():
            os.add_dll_directory(str(cti_dir))
    except Exception as exc:
        print("  add_dll_directory не удалось:", exc)

    patterns = ["MvCameraControl.dll", "GenApi_*.dll", "GCBase_*.dll",
                "Log_*.dll", "MvRender*.dll", "MVGigEVisionSDK*.dll",
                "MvProducerGEV.cti"]
    seen = set()
    cti_dir = Path(cti_dir)
    for pat in patterns:
        for dll in sorted(cti_dir.glob(pat)):
            if dll.name in seen:
                continue
            seen.add(dll.name)
            try:
                ctypes.WinDLL(str(dll))
                print(f"  OK   {dll.name}")
            except Exception as exc:
                print(f"  FAIL {dll.name} -> {exc}")
    if not seen:
        print("  рядом с .cti нет ни одной ожидаемой DLL — рантайм продюсера в другом месте")


def main():
    print("== ВЕРСИИ ==")
    print("frozen    :", bool(getattr(sys, "frozen", False)))
    print("python    :", platform.python_version(), "|", sys.executable)
    for name in ("harvesters", "genicam", "numpy", "cv2"):
        try:
            module = __import__(name)
            print(f"{name:<10}:", getattr(module, "__version__", "?"))
        except Exception as exc:
            print(f"{name:<10}: НЕ установлен ({exc})")

    line()
    print("== ПРОДЮСЕР / RUNTIME ==")
    try:
        from camera_core import _discover_cti, _find_mvs_runtime, _explain_error, MVS_GENTL_DIRS
    except Exception as exc:
        print("Не удалось импортировать camera_core:", exc)
        raise

    cti, source = _discover_cti()
    print("cti       :", cti, f"(источник: {source})")
    runtime = _find_mvs_runtime()
    print("runtime   :", runtime or "НЕ НАЙДЕН  <-- без него create() обычно падает с -1003")
    print("Папки установки MVS:")
    for d in MVS_GENTL_DIRS:
        print("   ", "ЕСТЬ " if Path(d).is_dir() else "нет  ", d)
    mvs_on_path = [d for d in os.environ.get("PATH", "").split(os.pathsep) if "MVS" in d.upper()]
    print("Записи 'MVS' в PATH:", mvs_on_path or "нет")

    line()
    print("== ПЕРЕМЕННЫЕ ОКРУЖЕНИЯ ==")
    for var in ("MVS_CTI_PATH", "GENICAM_GENTL64_PATH",
                "GENICAM_CACHE_V3_4", "GENICAM_CACHE_V3_3", "GENICAM_CACHE",
                "MVCAM_COMMON_RUNENV", "MVCAM_SDK_PATH", "PATH"):
        val = os.environ.get(var)
        if var == "PATH" and val:
            val = "\n      " + "\n      ".join(val.split(os.pathsep))
        print(f"  {var} = {val}")

    if cti is None:
        print("\n.cti не найден — дальше идти некуда. Установи MVS SDK или положи .cti в Driver/.")
        return

    line()
    _probe_runtime_dlls(Path(cti).parent)

    line()
    print("== ПЕРЕЧИСЛЕНИЕ + СОЗДАНИЕ ==")
    from harvesters.core import Harvester

    # логгер harvesters на DEBUG — покажет, что происходит при enumerate внутри
    # (часто ловит немую причину, почему устройств 0)
    hlog = logging.getLogger("harvesters")
    hlog.setLevel(logging.DEBUG)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("  [harvesters] %(levelname)s %(message)s"))
    hlog.addHandler(handler)

    h = Harvester(logger=hlog)
    h.add_file(str(cti))
    h.update()
    devices = h.device_info_list
    print("Найдено устройств:", len(devices))
    for i, d in enumerate(devices):
        try:
            print(f"  [{i}] serial={d.serial_number!r} "
                  f"model={getattr(d, 'model', None)!r} "
                  f"access_status={getattr(d, 'access_status', None)} "
                  f"id={getattr(d, 'id_', None)!r}")
        except Exception as exc:
            print(f"  [{i}] <ошибка чтения info: {exc}>")

    for i in range(len(devices)):
        line()
        print(f"create({i}) ...")
        ia = None
        try:
            ia = h.create(i)
            print("  create() OK. Пробую remote_device.node_map ...")
            try:
                node_map = ia.remote_device.node_map
                print("  node_map OK. Width =", node_map.Width.value,
                      "Height =", node_map.Height.value)
            except Exception as exc:
                print("  node_map ОШИБКА:", _explain_error(exc))
                traceback.print_exc()
        except Exception as exc:
            print("  create() ОШИБКА:", _explain_error(exc))
            traceback.print_exc()
        finally:
            if ia is not None:
                try:
                    ia.destroy()
                except Exception:
                    pass

    try:
        h.reset()
    except Exception:
        pass
    del h

    # ----------------------------------------------------------------------
    # STAGE 2: повторное открытие (двойной update + create). Раньше тут стабильно
    # падало -1003 на register_event. С compat-патчем должно проходить.
    # ----------------------------------------------------------------------
    line()
    print("== STAGE 2: повторный update() + create() (проверка compat-патча) ==")
    import gc
    gc.collect()
    h2 = Harvester(logger=hlog)
    h2.add_file(str(cti))
    h2.update()
    _ = list(h2.device_info_list)        # камера уже перечислена
    print("  делаю ВТОРОЙ update() перед create() ...")
    try:
        h2.update()                       # <-- лишний апдейт (воспроизведение бага)
        ia = h2.create(0)
        print("  create(0) после второго update(): OK ->",
              "Width =", ia.remote_device.node_map.Width.value)
        ia.destroy()
    except Exception as exc:
        print("  create(0) после второго update(): ОШИБКА ->", _explain_error(exc))
        traceback.print_exc()
    try:
        h2.reset()
    except Exception:
        pass
    del h2
    gc.collect()

    # ----------------------------------------------------------------------
    # STAGE 3: реальный путь приложения через manager.open_node_map().
    # ----------------------------------------------------------------------
    line()
    print("== STAGE 3: реальный путь приложения (manager.open_node_map) ==")
    try:
        from camera_core import manager
        manager.load_driver()
        manager.scan_cams()
        # берём РЕАЛЬНО найденную камеру (не хардкод старого серийника)
        serials = list(manager.cam_online.keys())
        if not serials:
            print("  STAGE 3: камер не найдено при scan_cams — пропуск")
            print("\nГотово. Пришли мне весь вывод этого скрипта.")
            return
        serial = serials[0]
        print("  открываю камеру:", serial)
        worker = manager.get(serial)
        node_map, ia = worker.open_node_map()
        if node_map is not None:
            print("  open_node_map(): OK ->",
                  "Width =", node_map.Width.value, "Height =", node_map.Height.value)
            print("  data_limit:", "получен" if worker.data_limit else "пусто")
        else:
            print("  open_node_map(): FAIL — смотри ERROR-запись выше/в логе приложения")
        if ia is not None:
            try:
                ia.destroy()
            except Exception:
                pass
    except Exception as exc:
        print("  STAGE 3 исключение:", _explain_error(exc))
        traceback.print_exc()

    print("\nГотово. Пришли мне весь вывод этого скрипта.")


if __name__ == "__main__":
    main()
