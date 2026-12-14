"""Поднимает веб-слой web_MVS для браузерных дымовых тестов: настоящий uvicorn на 127.0.0.1, но без lifespan
(камеры, плата, ПЛК, мониторинг, автообновление не стартуют) и с пустой песочницей вместо боевых данных.

    python tests/browser_serve.py <порт> <папка_данных>
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import paths  # noqa: E402

paths.DATA_DIR = Path(sys.argv[2])            # до импорта app: модули берут DATA_DIR при импорте
paths.DATA_DIR.mkdir(parents=True, exist_ok=True)

import os  # noqa: E402

os.chdir(ROOT)
os.environ.setdefault("MONITOR_RELEASE_URL", "")

import uvicorn  # noqa: E402

import app  # noqa: E402

uvicorn.run(app.app, host="127.0.0.1", port=int(sys.argv[1]), lifespan="off", log_level="warning")
