"""Один кадр RTSP-камеры в ОТДЕЛЬНОМ процессе — для сканера (scan_service.py).

Зачем отдельный процесс: открытия cv2.VideoCapture в одном процессе идут по очереди, и одно висящее открытие (до 30 с)
задерживало бы переподключение рабочих камер. Свой ffmpeg.exe в основной сборке не лежит (только DLL внутри OpenCV),
поэтому программа запускает сама себя: из исходников — этот файл, из сборки — `MaxVision.exe --scan-grab`.

Задание приходит одной строкой JSON в stdin (адрес с паролем не виден в списке процессов), ответ — в stdout:
строка `SCANGRAB <ширина> <высота> <байт>` и следом JPEG-миниатюра. Нет кадра — пустой вывод и код 1.
"""
import json
import os
import sys
import threading

MARK = b"SCANGRAB "


def _shrink(cv2, frame, width):
    h, w = frame.shape[:2]
    if w > width:
        frame = cv2.resize(frame, (width, max(1, round(h * width / w))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return buf.tobytes() if ok else None


def _frame(cv2, url):
    cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
    try:
        if not cap.isOpened():
            return None
        frame = None
        for _ in range(5):  # первые кадры часто серые/битые: берём не первый
            ok, f = cap.read()
            if ok and f is not None:
                frame = f
            elif frame is not None:
                break
        return frame
    finally:
        cap.release()


def main() -> int:
    task = json.loads(sys.stdin.buffer.readline().decode("utf-8"))
    # свой предел жизни: если приложение убили (обновление, диспетчер задач), процесс не должен остаться висеть
    guard = threading.Timer(float(task.get("limit") or 30), os._exit, args=(2,))
    guard.daemon = True
    guard.start()
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"
    # до импорта numpy: иначе OpenBLAS резервирует по буферу на каждое ядро (сотни МБ на процесс) ради одной миниатюры
    os.environ["OPENBLAS_NUM_THREADS"] = os.environ.get("SCAN_BLAS_THREADS", "1")
    import cv2
    cv2.setNumThreads(1)
    if task.get("selftest"):                       # SelfCheck: проверка, что дочерний процесс запускается и умеет JPEG
        import numpy as np
        frame = np.zeros((360, 640, 3), np.uint8)
    else:
        frame = _frame(cv2, task["url"])
    if frame is None:
        return 1
    jpeg = _shrink(cv2, frame, int(task.get("width") or 320))
    if not jpeg:
        return 1
    h, w = frame.shape[:2]
    sys.stdout.buffer.write(MARK + b"%d %d %d\n" % (w, h, len(jpeg)) + jpeg)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
