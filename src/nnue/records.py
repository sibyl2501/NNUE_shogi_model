"""学習用の局面ファイル（1件 104 バイト固定長）。engine/src/record.rs と同じ形。

固定長にしているのは、何千万件あっても numpy の memmap で「n 件目」をすぐ読めるため。
SQLite では数千万局面を速く読めない（設計案の学習の手順 4）。

    位置  大きさ  中身
      0    81    盤（升 0〜80 の駒番号）
     81    14    持ち駒 [先手, 後手] × [歩 香 桂 銀 金 角 飛]
     95     1    手番（0 = 先手、1 = 後手）
     96     2    手数
     98     2    探索の評価値（手番側から見た値。flags の bit0 が 0 なら使わない）。
                 bit4 が 1 なら、代わりに「同じ局面が出た対局の勝敗の平均 × MEAN_RESULT_SCALE」
    100     2    指した手／最善手（エンジンの 16 ビットの形）
    102     1    勝敗（手番側から見て 勝ち=1 引き分け=0 負け=-1）
    103     1    flags（下の FLAG_*）
"""

import os
from pathlib import Path

import numpy as np

from . import constants as C

RECORD_DTYPE = np.dtype([
    ("board", "u1", (81,)),
    ("hand", "u1", (2, 7)),
    ("stm", "u1"),
    ("ply", "<u2"),
    ("score", "<i2"),
    ("move", "<u2"),
    ("result", "i1"),
    ("flags", "u1"),
])
assert RECORD_DTYPE.itemsize == 104

FLAG_HAS_SCORE = 1
FLAG_IN_CHECK = 2
FLAG_LAST_CAPTURE = 4
FLAG_BEST_CAPTURE = 8     # 自己対局のデータだけに付く
FLAG_MEAN_RESULT = 16     # 棋譜の変換だけで付く（棋譜には評価値がないので、その欄を使う）
MEAN_RESULT_SCALE = 10000


def open_records(path, in_memory=None, max_memory_bytes=4 << 30):
    """局面ファイルを開く。小さければメモリに読み込み、大きければ memmap で開く。"""
    path = Path(path)
    size = path.stat().st_size
    if size % RECORD_DTYPE.itemsize != 0:
        raise ValueError(f"{path} の大きさ {size} が 104 の倍数ではありません（壊れているか途中で切れています）")
    if size == 0:
        return np.zeros(0, dtype=RECORD_DTYPE)
    if in_memory is None:
        in_memory = size <= max_memory_bytes
    if in_memory:
        return np.fromfile(path, dtype=RECORD_DTYPE)
    return np.memmap(path, dtype=RECORD_DTYPE, mode="r")


def write_records(path, records):
    """仮ファイルに書いてから名前を変える（途中で止まっても壊れたファイルが残らない、N-08）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        np.asarray(records, dtype=RECORD_DTYPE).tofile(f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class RecordWriter:
    """少しずつ書き足していく書き手。close したときに仮ファイルから本来の名前に変える。"""

    def __init__(self, path, buffer_records=65536):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.tmp = self.path.with_name(self.path.name + ".tmp")
        self.f = open(self.tmp, "wb")
        self.buf = []
        self.buffer_records = buffer_records
        self.count = 0

    def add(self, rec):
        self.buf.append(rec)
        self.count += 1
        if len(self.buf) >= self.buffer_records:
            self.flush()

    def add_many(self, recs):
        if len(recs):
            self.flush()
            np.asarray(recs, dtype=RECORD_DTYPE).tofile(self.f)
            self.count += len(recs)

    def flush(self):
        if self.buf:
            np.array(self.buf, dtype=RECORD_DTYPE).tofile(self.f)
            self.buf = []

    def close(self):
        self.flush()
        self.f.flush()
        os.fsync(self.f.fileno())
        self.f.close()
        os.replace(self.tmp, self.path)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *a):
        if exc_type is None:
            self.close()
        else:
            self.f.close()
            self.tmp.unlink(missing_ok=True)


def encode_cshogi_move(move):
    """cshogi の指し手 → エンジンの 16 ビットの指し手。"""
    import cshogi
    to = cshogi.move_to(move)
    if cshogi.move_is_drop(move):
        pt = C.CSHOGI_HAND_TO_PT[cshogi.move_drop_hand_piece(move)]
        return to | (pt << 7) | (1 << 14)
    frm = cshogi.move_from(move)
    return to | (frm << 7) | ((1 << 15) if cshogi.move_is_promotion(move) else 0)


def decode_move_usi(m16):
    """エンジンの 16 ビットの指し手 → USI 文字列。"""
    m16 = int(m16)
    if m16 == 0:
        return "none"
    to = m16 & 0x7F
    frm = (m16 >> 7) & 0x7F

    def sq(s):
        return f"{s // 9 + 1}{chr(ord('a') + s % 9)}"

    if m16 & (1 << 14):
        return f"{' PLNSBRGK'[frm]}*{sq(to)}"
    return sq(frm) + sq(to) + ("+" if m16 & (1 << 15) else "")


def record_from_board(board, move=0, result=0, score=None, last_capture=False):
    """cshogi.Board から 1 件作る。cshogi の盤・持ち駒の番号はエンジンと同じ並び。"""
    r = np.zeros((), dtype=RECORD_DTYPE)
    r["board"] = np.asarray(board.pieces, dtype=np.uint8)
    r["hand"] = np.asarray(board.pieces_in_hand, dtype=np.uint8)
    r["stm"] = board.turn
    r["ply"] = min(board.move_number, 65535)
    r["move"] = move
    r["result"] = result
    flags = 0
    if score is not None:
        r["score"] = int(np.clip(score, -32767, 32767))
        flags |= FLAG_HAS_SCORE
    if board.is_check():
        flags |= FLAG_IN_CHECK
    if last_capture:
        flags |= FLAG_LAST_CAPTURE
    r["flags"] = flags
    return r


def record_to_sfen(r):
    """1 件 → SFEN 文字列（エンジンに渡して確かめるため）。"""
    names = {1: "P", 2: "L", 3: "N", 4: "S", 5: "B", 6: "R", 7: "G", 8: "K"}
    rows = []
    board = r["board"]
    for rank in range(9):
        s, empty = "", 0
        for file in range(8, -1, -1):
            pc = int(board[file * 9 + rank])
            if pc == 0:
                empty += 1
                continue
            if empty:
                s += str(empty)
                empty = 0
            pt = pc & 15
            raw = pt - 8 if pt > 8 else pt
            ch = names[raw]
            if pc & 16:
                ch = ch.lower()
            s += ("+" if pt > 8 else "") + ch
        if empty:
            s += str(empty)
        rows.append(s)
    hand = ""
    order = [6, 5, 4, 3, 2, 1, 0]  # 飛 角 金 銀 桂 香 歩（局面ファイルの並びの添字）
    letters = ["P", "L", "N", "S", "G", "B", "R"]
    for c in range(2):
        for k in order:
            n = int(r["hand"][c][k])
            if n:
                ch = letters[k] if c == 0 else letters[k].lower()
                hand += (str(n) if n > 1 else "") + ch
    return f"{'/'.join(rows)} {'b' if int(r['stm']) == 0 else 'w'} {hand or '-'} {max(int(r['ply']), 1)}"
