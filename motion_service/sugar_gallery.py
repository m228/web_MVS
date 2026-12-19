"""Original sugar reference photos live outside the frequently polled config."""
import base64
import hashlib
import os
import re
from pathlib import Path
import tempfile
import time

import cv2
import numpy as np

import motion_color
from motion_engine import scale_points


def folder(root, cid):
    return Path(root) / "sugar_refs" / hashlib.sha256(cid.encode()).hexdigest()[:24]


def store(root, cid, raw):
    dest = folder(root, cid)
    dest.mkdir(parents=True, exist_ok=True)
    suffix = ".png" if raw.startswith(b"\x89PNG") else ".jpg"
    file = dest / (hashlib.sha256(raw).hexdigest() + suffix)
    if not file.exists():
        with tempfile.NamedTemporaryFile(dir=dest, delete=False) as tmp:
            tmp.write(raw)
        try:
            os.replace(tmp.name, file)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return file.name


def keep_saved(root, old, new):
    """Only retire originals after a successful config write. Allow time for pending uploads."""
    def names(cam):
        return {r["sample"]["photo"] for z in cam.get("zones", [])
                for rows in z.get("sugar", {}).get("gallery", {}).values()
                for r in rows if r["sample"].get("photo")}
    current = {c["id"]: names(c) for c in new["cameras"]}
    for cam in old["cameras"]:
        cid = cam["id"]
        removed = names(cam) - current.get(cid, set())
        for file in folder(root, cid).glob("*"):
            if file.name in current.get(cid, set()) or not re.fullmatch(r"[a-f0-9]{64}\.(?:jpg|png)", file.name):
                continue
            try:
                if file.name in removed or file.stat().st_mtime < time.time() - 86400:
                    file.unlink(missing_ok=True)
            except OSError:
                pass


def upload(root, cid, req):
    data = req.get("photo")
    if not isinstance(data, str) or not data or len(data) > 26666668:
        raise ValueError("Нужен JPG или PNG до 20 МБ")
    raw = base64.b64decode(data, validate=True)
    if not raw.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
        raise ValueError("Нужен JPG или PNG")
    try:
        frame = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    except cv2.error as exc:
        raise ValueError("Не удалось прочитать фото") from exc
    if frame is None:
        raise ValueError("Не удалось прочитать фото")
    h, w = frame.shape[:2]
    size = req.get("frame_size")
    if not size or min(size) <= 0 or abs(w * size[1] / (h * size[0]) - 1) > .015:
        raise ValueError("Нужен полный кадр этой камеры без обрезки")
    points = scale_points(req["points"], size, (w, h))
    (x, y, bw, bh), mask, _ = motion_color.crop_mask(points, (w, h))
    sq = frame[y:y+bh, x:x+bw]
    kind = "white" if req["what"] == "sugar_file_white" else "empty"
    if kind == "white":
        ref = motion_color.sugar_white(sq, mask)
    else:
        patch = motion_color.small_patch(cv2.cvtColor(sq, cv2.COLOR_BGR2GRAY))
        ref = dict(g=patch.round().astype(int).ravel().tolist(), ring=None)
    ts = req.get("photo_ts")
    if isinstance(ts, (float, int)) and 946684800 < ts <= time.time()+86400:
        ref["ts"] = ts
    ref.update(thumb=motion_color.jpeg_b64(sq, 300), photo=store(root, cid, raw))
    return {kind: ref}
