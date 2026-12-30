"""モデル（評価関数ファイル＝学習したパラメーターだけのファイル）の確認と取り込み。

Colab で学習したモデルは Google ドライブの shogi_nnue/models/ に置かれる。
Mac の「Google ドライブ」フォルダ（パソコン版ドライブ）を見に行き、新しいものを models/nnue/ にコピーする。
コピーする前に、エンジンと同じ確認（形式の印・版・構造・整数化のきまり・大きさ・チェックサム）をする。
"""

import glob
import os
import shutil
import struct
import zlib
from pathlib import Path

from nnue import constants as C

from .settings import APP_DIR, MODELS_DIR

# 重みの部分の大きさ（エンジンの nnue.rs と同じ計算）
_WEIGHTS = (C.FT_OUT * 2 + C.HALFKP_DIMS * C.FT_OUT * 2 + C.L1_OUT * 4 + C.L1_OUT * C.L1_IN
            + C.L2_OUT * 4 + C.L2_OUT * C.L1_OUT + 4 + C.L2_OUT * 4)


def model_info(path, verify=False):
    """見出しを読む。返り値：{"ok", "reason", "description", "size", "mtime"}。
    verify=True ならチェックサムまで確かめる（64MB を読むので 0.1 秒ほどかかる）。"""
    path = Path(path)
    info = {"path": path, "name": path.stem, "ok": False, "reason": "", "description": "",
            "size": 0, "mtime": 0}
    try:
        st = path.stat()
        info["size"], info["mtime"] = st.st_size, st.st_mtime
        with open(path, "rb") as f:
            head = f.read(1 << 16)
        if head[:8] != C.MAGIC:
            info["reason"] = "このエンジン用の評価関数ファイルではありません（先頭の印が違う）"
            return info
        pos = 8
        (ver,) = struct.unpack_from("<I", head, pos)
        pos += 4
        if ver != C.FORMAT_VERSION:
            info["reason"] = f"形式の版が違います（{ver}）"
            return info
        strs = []
        for _ in range(2):
            (n,) = struct.unpack_from("<I", head, pos)
            pos += 4
            strs.append(head[pos:pos + n].decode("utf-8", "replace"))
            pos += n
        arch, desc = strs
        info["description"] = desc
        if arch != C.ARCH_NAME:
            info["reason"] = f"構造が違います（{arch}）"
            return info
        quant = struct.unpack_from("<4i", head, pos)
        dims = struct.unpack_from("<4I", head, pos + 16)
        pos += 32
        if quant != (C.FT_SCALE, C.WEIGHT_SHIFT, C.OUT_WEIGHT_SCALE, C.EVAL_SCALE) or \
                dims != (C.HALFKP_DIMS, C.FT_OUT, C.L1_OUT, C.L2_OUT):
            info["reason"] = "整数化のきまりか層の大きさが違います"
            return info
        if st.st_size != pos + _WEIGHTS + 4:
            info["reason"] = "ファイルの大きさが違います（途中までしか届いていない可能性）"
            return info
        if verify:
            data = path.read_bytes()
            if struct.unpack_from("<I", data, len(data) - 4)[0] != (zlib.crc32(data[:-4]) & 0xFFFFFFFF):
                info["reason"] = "チェックサムが合いません（壊れているか、同期の途中です）"
                return info
        info["ok"] = True
    except (OSError, struct.error) as e:
        info["reason"] = f"読めません：{e}"
    return info


def list_models():
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    return [model_info(p) for p in sorted(MODELS_DIR.glob("*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)]


def detect_drive_dir():
    """Mac の「パソコン版 Google ドライブ」のマイドライブの中の shogi_nnue フォルダを探す。"""
    home = Path.home()
    pats = [str(home / "Library" / "CloudStorage" / "GoogleDrive-*" / name / "shogi_nnue")
            for name in ("マイドライブ", "My Drive")]
    pats += ["/Volumes/GoogleDrive/マイドライブ/shogi_nnue", "/Volumes/GoogleDrive/My Drive/shogi_nnue"]
    for pat in pats:
        hits = sorted(glob.glob(pat))
        if hits:
            return Path(hits[0])
    # まだ shogi_nnue がなければ、マイドライブそのものを探して、その下を提案する
    for name in ("マイドライブ", "My Drive"):
        hits = sorted(glob.glob(str(home / "Library" / "CloudStorage" / "GoogleDrive-*" / name)))
        if hits:
            return Path(hits[0]) / "shogi_nnue"
    return None


def import_new_models(drive_dir):
    """ドライブの models/ にあって、手元にない（または中身が新しい）モデルを取り込む。
    返り値：(取り込んだ名前の一覧, 取り込めなかった (名前, 理由) の一覧)"""
    src_dir = Path(drive_dir) / "models"
    added, skipped = [], []
    if not src_dir.exists():
        return added, skipped
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for src in sorted(src_dir.glob("*.bin")):
        dst = MODELS_DIR / src.name
        if dst.exists() and dst.stat().st_size == src.stat().st_size and dst.stat().st_mtime >= src.stat().st_mtime:
            continue
        info = model_info(src, verify=True)
        if not info["ok"]:
            skipped.append((src.name, info["reason"]))
            continue
        tmp = dst.with_name(dst.name + ".tmp")
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        for extra in (".quant.json",):  # 整数化の確認結果があれば一緒に
            e = src.with_name(src.name + extra)
            if e.exists():
                shutil.copy2(e, MODELS_DIR / e.name)
        added.append(src.name)
    return added, skipped


def add_model_file(src):
    """手元のファイルを models/nnue/ に取り込む。返り値：(成功したか, 理由かファイル名)"""
    info = model_info(src, verify=True)
    if not info["ok"]:
        return False, info["reason"]
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    dst = MODELS_DIR / Path(src).name
    if Path(src).resolve() != dst.resolve():
        tmp = dst.with_name(dst.name + ".tmp")
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    return True, dst.name


def _copytree(src, dst, ignore=None):
    dst = Path(dst)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=ignore)


def export_code_to_drive(drive_dir):
    """学習に要るコード（src/nnue・ノートブック・pyproject.toml）だけをドライブの shogi_nnue/code/ に書き出す。
    Colab ではここから読み込むので、GitHub の権限がなくても学習できる。エンジン（Rust）は送らない。"""
    code = Path(drive_dir) / "code"
    code.mkdir(parents=True, exist_ok=True)
    ign = shutil.ignore_patterns("__pycache__", "*.pyc")
    _copytree(APP_DIR / "src" / "nnue", code / "src" / "nnue", ignore=ign)
    _copytree(APP_DIR / "notebooks", code / "notebooks", ignore=shutil.ignore_patterns(".ipynb_checkpoints"))
    shutil.copy2(APP_DIR / "pyproject.toml", code / "pyproject.toml")
    # ノートブックはドライブの直下にも置いて、Colab から開きやすくする
    shutil.copy2(APP_DIR / "notebooks" / "train_nnue_colab.ipynb", Path(drive_dir) / "train_nnue_colab.ipynb")
    return code


def export_data_to_drive(data_dir, drive_dir):
    """Mac で作った教師データ（data/nnue/<名前>/）をドライブの shogi_nnue/data/<名前>/ にコピーする。"""
    data_dir = Path(data_dir)
    dst = Path(drive_dir) / "data" / data_dir.name
    dst.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in data_dir.iterdir():
        if f.suffix in (".bin", ".json") and not f.name.endswith(".tmp"):
            shutil.copy2(f, dst / f.name)
            n += 1
    return dst, n
