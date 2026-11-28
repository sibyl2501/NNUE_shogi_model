"""アプリが使うフォルダの場所。

すべて「アプリのフォルダ」（このリポジトリの一番上、ShogiNNUE.app と同じ場所）からの相対で決める。
.app の中に隠さず、普通のフォルダとして見えるようにするため。
"""

import os
import sys
from pathlib import Path

# src/shogi_app/paths.py → 2 つ上がアプリのフォルダ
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


def eval_files():
    """models/nnue/ にある評価関数ファイル（新しい順）。"""
    if not MODELS_DIR.exists():
        return []
    return sorted(MODELS_DIR.glob("*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
