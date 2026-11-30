"""Иконки панели «MaxVision панель» из значка MaxVision (maxvision.png рядом).

Запуск (из корня репозитория, нужны только numpy и opencv из venv программы):
    .venv\\Scripts\\python.exe monitor_server\\tools\\make_icons.py
Результат кладётся в monitor_server\\static\\: icon-192.png, icon-512.png (для браузера и «установить как приложение») и panel.ico
(для ярлыка на рабочем столе; внутри PNG 16–256 px). Готовые файлы лежат в репозитории — запускать скрипт нужно только чтобы поменять значок.
"""
import struct
from pathlib import Path

import cv2
import numpy as np

OUT = Path(__file__).resolve().parent.parent / "static"
ICO_SIZES = (256, 128, 64, 48, 32, 16)

SOURCE = Path(__file__).resolve().parent / "maxvision.png"     # значок MaxVision (глаз на чёрном)


def draw() -> np.ndarray:
    """BGRA-картинка значка из SOURCE."""
    img = cv2.imdecode(np.frombuffer(SOURCE.read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED)   # путь может быть не латиницей
    assert img is not None and img.shape[2] == 4, "maxvision.png: нужен PNG с прозрачностью"
    return img


def png_bytes(img: np.ndarray, size: int) -> bytes:
    small = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", small)
    assert ok
    return buf.tobytes()


def ico_bytes(img: np.ndarray, sizes=ICO_SIZES) -> bytes:
    """ICO с PNG внутри (формат понимает Windows Vista и новее): заголовок, таблица записей, данные."""
    pngs = [(sz, png_bytes(img, sz)) for sz in sizes]
    head = struct.pack("<HHH", 0, 1, len(pngs))
    offset = 6 + 16 * len(pngs)
    table, data = b"", b""
    for sz, png in pngs:
        table += struct.pack("<BBBBHHII", sz % 256, sz % 256, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    return head + table + data


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    img = draw()
    (OUT / "icon-192.png").write_bytes(png_bytes(img, 192))
    (OUT / "icon-512.png").write_bytes(png_bytes(img, 512))
    (OUT / "panel.ico").write_bytes(ico_bytes(img))
    for n in ("icon-192.png", "icon-512.png", "panel.ico"):
        print(n, (OUT / n).stat().st_size, "байт")


if __name__ == "__main__":
    main()
