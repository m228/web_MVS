"""Disk layout shared by the application, exports and offline maintenance."""
import ctypes
import os
from contextlib import contextmanager
from pathlib import Path

MARKER = ".maxvision-data-v2"
PENDING = ".maxvision-transfer.json"
CORE = ("cam_events.db", "sysmon.db", "mvs.db", "plate_config.json",
        "plate_config.backup.json", "plate_config.last_good.json", "plate_config.corrupt.json",
        "rtsp_cameras.json", "monitor.json", "day_capture.json", "save_settings.json",
        "auth_settings.json", "auth_denied.json", "enroll.json")
MOVED = {name: "data/core/" + name for name in CORE}
MOVED.update({
    "data/ui_layout.json": "data/core/ui_layout.json",
    "data/opcua_secret.json": "data/core/opcua_secret.json",
    "motion_service/data": "data/motion", "voice_service/data": "data/voice",
    "config_backups": "backups/core", "data/config_backups": "backups/multi",
})
MOVED.update({key: "data/media/" + key for key in ("day_shots", "event_shots", "dataset", "Videos")})


def location(root, key):
    root = Path(root)
    if (root / MARKER).is_file():
        return root / MOVED[key]
    if key == "motion_service/data" and os.environ.get("MOTION_DATA"):
        # Standalone Motion starts with its service folder as the working directory.
        return root / "motion_service" / os.environ["MOTION_DATA"]
    return root / key


@contextmanager
def installation_lock(root, exclusive):
    """Shared runtime handle or exclusive maintenance handle, released by Windows on crash."""
    if os.name != "nt":
        yield
        return
    from ctypes import wintypes
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    create = api.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    handle = create(str(root / ".maxvision-data.lock"), 0x80000000, 0 if exclusive else 1,
                    None, 4, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        code = ctypes.get_last_error()
        if code == 32:
            raise OSError("Файл .maxvision-data.lock занят. Проверьте, не открыто ли другое окно DataMaintenance. Не удаляйте файл блокировки.")
        raise ctypes.WinError(code)
    try:
        if not exclusive and (root / PENDING).exists():
            raise SystemExit("Обслуживание не завершено. Запустите DataMaintenance.")
        yield
    finally:
        api.CloseHandle.argtypes = [wintypes.HANDLE]
        api.CloseHandle(handle)
