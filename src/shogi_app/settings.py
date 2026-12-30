"""アプリが使うフォルダの場所と、設定の保存。

すべて「アプリのフォルダ」（このリポジトリの一番上、ShogiNNUE.app と同じ場所）からの相対で決める。
.app の中に隠さず、普通のフォルダとして見えるようにするため。
設定はアプリのフォルダの settings.json に、仮ファイルに書いてから名前を変えて保存する。
"""

import json
import os
import sys
from pathlib import Path

# src/shogi_app/settings.py → 2 つ上がアプリのフォルダ
APP_DIR = Path(os.environ.get("SHOGI_NNUE_HOME", Path(__file__).resolve().parents[2]))
ENGINE_DIR = APP_DIR / "engine"
ENGINE = ENGINE_DIR / "target" / "release" / ("shogi-nnue-engine.exe" if sys.platform == "win32" else "shogi-nnue-engine")
MODELS_DIR = APP_DIR / "models" / "nnue"
DATA_DIR = APP_DIR / "data" / "nnue"
KIFU_DIR = APP_DIR / "kifu"            # 対局の棋譜を保存する場所
NOTEBOOKS_DIR = APP_DIR / "notebooks"
SETTINGS_FILE = APP_DIR / "settings.json"
LOG_DIR = APP_DIR / "logs"
SRC_DIR = APP_DIR / "src"


def ensure_dirs():
    for d in (MODELS_DIR, DATA_DIR, KIFU_DIR, LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)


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
