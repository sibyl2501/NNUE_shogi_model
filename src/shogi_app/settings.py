"""設定の保存（アプリのフォルダの settings.json）。仮ファイルに書いてから名前を変える。"""

import json
import os

from .paths import SETTINGS_FILE

DEFAULTS = {
    "eval_file": "",          # 空なら駒の点数
    "hash_mb": 256,
    "play_seconds": 1,
    "human_color": 0,         # 0 = 人が先手、1 = 人が後手
    "analysis_ms": 500,
    "gensfen": {"name": "selfplay_gen1", "count": 1000000, "depth": 6, "threads": 4, "random_moves": 8, "seed": 1},
}


def load():
    s = json.loads(json.dumps(DEFAULTS))
    try:
        s.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return s


def save(s):
    tmp = SETTINGS_FILE.with_name(SETTINGS_FILE.name + ".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, SETTINGS_FILE)
