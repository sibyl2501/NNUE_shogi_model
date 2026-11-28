"""HalfKP 特徴量を局面ファイルの記録からまとめて作る（numpy で一括計算）。

1 局面で「ある」になる特徴量は、玉以外の駒の数と同じ（平手の駒なら必ず 38 個）。
それを手番側の視点・相手側の視点の 2 通り作る。

- 先手の視点：  先手玉の升 × 1548 ＋ BonaPiece
- 後手の視点：  盤を180度回して先後を入れ替える。玉の升は 80 − 後手玉の升、BonaPiece は FLIP_BP で反転

学習（PyTorch の EmbeddingBag）にそのまま渡せるよう、全局面の番号を 1 列に並べ、
各局面の始まりの位置（offsets）を一緒に返す。
"""

import numpy as np

from . import constants as C


def halfkp_batch(records):
    """記録の配列 → 学習に使う特徴量の番号。

    返り値（dict）:
      us, them      : 手番側・相手側の視点の HalfKP の番号（長さ M、全局面を 1 列に並べたもの）
      us_p, them_p  : 同じ順の BonaPiece（玉の位置によらない「P」特徴量。factorizer 用）
      offsets       : 各局面の始まりの位置（長さ N）
      counts        : 各局面の特徴量の数（平手の駒なら 38）
    """
    board = np.asarray(records["board"]).astype(np.int64)
    hand = np.asarray(records["hand"])
    stm = np.asarray(records["stm"]).astype(np.int64)
    n = board.shape[0]

    pt = board & 15
    board_valid = (board != 0) & (pt != C.KING)
    bp_board = C.BOARD_BASE[board] + np.arange(81)
    # 持ち駒：k 枚持っていれば 1〜k 枚目の枠が「ある」
    hand_valid = hand[:, C.HAND_SLOT_COLOR, C.HAND_SLOT_KIND] > C.HAND_SLOT_INDEX
    bp_hand = np.broadcast_to(C.HAND_SLOT_BP, (n, C.HAND_SLOT_BP.shape[0]))

    bp = np.concatenate([bp_board, bp_hand], axis=1)
    valid = np.concatenate([board_valid, hand_valid], axis=1)
    kb = np.argmax(board == C.B_KING, axis=1)
    kw = np.argmax(board == C.W_KING, axis=1)

    rows, cols = np.nonzero(valid)
    bpv = bp[rows, cols]
    flipped = C.FLIP_BP[bpv]
    black_view = kb[rows] * C.FE_END + bpv
    white_view = (80 - kw[rows]) * C.FE_END + flipped
    black_to_move = stm[rows] == 0

    counts = valid.sum(axis=1)
    offsets = np.zeros(n, dtype=np.int64)
    if n > 1:
        offsets[1:] = np.cumsum(counts)[:-1]
    return {
        "us": np.where(black_to_move, black_view, white_view),
        "them": np.where(black_to_move, white_view, black_view),
        "us_p": np.where(black_to_move, bpv, flipped),
        "them_p": np.where(black_to_move, flipped, bpv),
        "offsets": offsets,
        "counts": counts,
    }


def perspective_features(record, perspective):
    """1 局面の、先手(0)／後手(1)の視点の特徴量の番号（小さい順）。エンジンとの照合用。"""
    f = halfkp_batch(np.asarray([record]))
    black_to_move = int(record["stm"]) == 0
    key = "us" if (perspective == 0) == black_to_move else "them"
    return sorted(int(x) for x in f[key])
