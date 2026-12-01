"""cls_model — PT-модель классификации картинок (ultralytics, YOLO-cls). Классы берутся из самой модели."""
from __future__ import annotations

import os
from typing import Optional

MODEL_EXTS = (".pt",)


class ClsModel:
    def __init__(self, path: str, device: Optional[str] = None):
        from ultralytics import YOLO
        if not os.path.isfile(path):
            raise FileNotFoundError("файла модели нет: %s" % path)
        self.model = YOLO(path)
        if self.model.task != "classify":
            raise ValueError("нужна модель классификации (YOLO-cls), а это «%s»" % self.model.task)
        self.name = os.path.basename(path)
        self.classes = [self.model.names[i] for i in sorted(self.model.names)]
        self.imgsz = int((getattr(self.model, "overrides", {}) or {}).get("imgsz") or 320)
        if device is None:
            import torch
            device = "0" if torch.cuda.is_available() else "cpu"
        self.device = device

    def info(self) -> dict:
        return {"name": self.name, "classes": self.classes, "imgsz": self.imgsz, "device": self.device}

    def predict(self, image) -> dict:
        """PIL-картинка → {класс: вероятность} по всем классам."""
        r = self.model.predict(image, imgsz=self.imgsz, device=self.device, verbose=False)[0]
        p = r.probs.data.tolist()
        return {r.names[i]: round(float(v), 4) for i, v in enumerate(p)}
