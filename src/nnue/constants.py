"""エンジン（engine/src/types.rs・bona.rs・nnue.rs）と同じ決まりごと。

ここの数字を変えるときは、必ずエンジン側も同じに変える。
tests/test_engine_consistency.py が、エンジンの出す特徴量の番号と一致するかを確かめている。
"""

import numpy as np

# ---- 駒の番号（cshogi・やねうら王と同じ）。成ると +8、後手は +16 ----
PAWN, LANCE, KNIGHT, SILVER, BISHOP, ROOK, GOLD, KING = 1, 2, 3, 4, 5, 6, 7, 8
PRO_PAWN, PRO_LANCE, PRO_KNIGHT, PRO_SILVER, HORSE, DRAGON = 9, 10, 11, 12, 13, 14
WHITE_BIT = 16
B_KING = KING
W_KING = KING + WHITE_BIT

# 局面ファイルの持ち駒の並び（cshogi の pieces_in_hand と同じ）：歩 香 桂 銀 金 角 飛
RECORD_HAND_ORDER = [PAWN, LANCE, KNIGHT, SILVER, GOLD, BISHOP, ROOK]
HAND_MAX = [18, 4, 4, 4, 4, 2, 2]

# ---- BonaPiece（玉以外の「駒の種類・先後・場所」の通し番号）----
F_HAND = {PAWN: 1, LANCE: 39, KNIGHT: 49, SILVER: 59, GOLD: 69, BISHOP: 79, ROOK: 85}
E_HAND = {PAWN: 20, LANCE: 44, KNIGHT: 54, SILVER: 64, GOLD: 74, BISHOP: 82, ROOK: 88}
FE_HAND_END = 90
F_BOARD = {PAWN: 90, LANCE: 252, KNIGHT: 414, SILVER: 576, GOLD: 738, BISHOP: 900,
           HORSE: 1062, ROOK: 1224, DRAGON: 1386}
E_BOARD = {PAWN: 171, LANCE: 333, KNIGHT: 495, SILVER: 657, GOLD: 819, BISHOP: 981,
           HORSE: 1143, ROOK: 1305, DRAGON: 1467}
FE_END = 1548

HALFKP_DIMS = 81 * FE_END  # 125,388
FT_OUT = 256
L1_IN = FT_OUT * 2
L1_OUT = 32
L2_OUT = 32

# ---- 評価関数ファイル ----
ARCH_NAME = "HalfKP_256x2_32_32"
MAGIC = b"SHOGINNU"
FORMAT_VERSION = 1
FT_SCALE = 127          # 特徴変換層：小数の 1.0 = 整数の 127
WEIGHT_SHIFT = 6        # 隠れ層の重み：小数の 1.0 = 64
OUT_WEIGHT_SCALE = 1024  # 出力層の重み
EVAL_SCALE = 600        # 勝率 = 1 / (1 + exp(-評価値 / 600))
HIDDEN_WEIGHT_LIMIT = 127 / (1 << WEIGHT_SHIFT)  # 8ビットに入る重みの上限（約 1.98）


def _board_base():
    t = np.zeros(32, dtype=np.int32)
    gold_like = [GOLD, PRO_PAWN, PRO_LANCE, PRO_KNIGHT, PRO_SILVER]
    for pt in range(1, 15):
        if pt == KING:
            continue
        key = GOLD if pt in gold_like else pt
        t[pt] = F_BOARD[key]
        t[pt + WHITE_BIT] = E_BOARD[key]
    return t


BOARD_BASE = _board_base()

# HAND_BASE[色][局面ファイルの並びの添字]
HAND_BASE = np.array([[F_HAND[pt] for pt in RECORD_HAND_ORDER],
                      [E_HAND[pt] for pt in RECORD_HAND_ORDER]], dtype=np.int32)


def _flip_bp():
    t = np.zeros(FE_END, dtype=np.int32)
    for pt, n in zip(RECORD_HAND_ORDER, HAND_MAX):
        for i in range(n):
            t[F_HAND[pt] + i] = E_HAND[pt] + i
            t[E_HAND[pt] + i] = F_HAND[pt] + i
    for bp in range(FE_HAND_END, FE_END):
        b, sq = divmod(bp - FE_HAND_END, 81)
        t[bp] = FE_HAND_END + (b ^ 1) * 81 + (80 - sq)
    return t


FLIP_BP = _flip_bp()

# 持ち駒の「何枚目か」の枠：先手 38 枠 ＋ 後手 38 枠。
# 各枠の (色, 局面ファイルの並びの添字, 何枚目(0始まり), BonaPiece)
_slots = []
for c in range(2):
    for k, (pt, n) in enumerate(zip(RECORD_HAND_ORDER, HAND_MAX)):
        for i in range(n):
            _slots.append((c, k, i, int(HAND_BASE[c, k]) + i))
HAND_SLOT_COLOR = np.array([s[0] for s in _slots], dtype=np.int64)
HAND_SLOT_KIND = np.array([s[1] for s in _slots], dtype=np.int64)
HAND_SLOT_INDEX = np.array([s[2] for s in _slots], dtype=np.int64)
HAND_SLOT_BP = np.array([s[3] for s in _slots], dtype=np.int64)

# 駒打ちの駒：cshogi の持ち駒番号（歩0 香1 桂2 銀3 金4 角5 飛6）→ エンジンの駒の種類
CSHOGI_HAND_TO_PT = [PAWN, LANCE, KNIGHT, SILVER, GOLD, BISHOP, ROOK]


def win_rate(value):
    """評価値 → 勝率（手番側）。"""
    return 1.0 / (1.0 + np.exp(-np.asarray(value, dtype=np.float64) / EVAL_SCALE))
