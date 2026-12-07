"""Манифест учебного набора тренажёра: размер и sha256 каждого ролика из папки набора.

    python -X utf8 scripts/make_trainer_manifest.py [папка_с_роликами] [--base-url URL]

Папка по умолчанию data/training_pack. Результат: page/static/trainer-pack.json (коммитится).
Сами ролики в репозиторий не кладут: их выкладывают файлами релиза `trainer-pack` (имя файла = имя ролика),
а программа сверяет скачанное с этим манифестом.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import trainer_api    # noqa: E402
import trainer_pack   # noqa: E402

BASE_URL = "https://github.com/m228/web_MVS/releases/download/trainer-pack/"
OUT = ROOT / "page" / "static" / "trainer-pack.json"


def build(pack_dir: Path, base_url: str = BASE_URL) -> dict:
    files = {}
    for n in trainer_api.PACK_FILES:
        p = pack_dir / n
        if p.is_file():
            files[n] = {"size": p.stat().st_size, "sha256": trainer_pack.sha256_file(p)}
    return {"base_url": base_url, "files": files}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pack_dir", nargs="?", default=str(ROOT / "data" / "training_pack"))
    ap.add_argument("--base-url", default=BASE_URL)
    a = ap.parse_args()
    m = build(Path(a.pack_dir), a.base_url)
    missing = [n for n in trainer_api.PACK_FILES if n not in m["files"]]
    if missing:
        print("нет роликов, в манифест не попали:", ", ".join(missing))
        return 1
    OUT.write_text(json.dumps(m, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("манифест:", OUT, "роликов:", len(m["files"]), "всего МБ: %.1f" % (sum(v["size"] for v in m["files"].values()) / 1048576))
    return 0


if __name__ == "__main__":
    sys.exit(main())
