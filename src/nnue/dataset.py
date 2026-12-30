"""学習用の局面ファイルを、ミニバッチ（特徴量の番号と正解）にして渡す。

- 毎回の並び（シャッフル）は「乱数の種 ＋ 何周目か」で決まるので、途中で止めても
  同じ並びの続きから再開できる（Colab の接続が切れても大丈夫なように）
- 特徴量の計算（numpy）は裏のスレッドで先に進めておき、GPU を待たせない

HalfKP 特徴量を局面ファイルの記録からまとめて作る（numpy で一括計算）。

1 局面で「ある」になる特徴量は、玉以外の駒の数と同じ（平手の駒なら必ず 38 個）。
それを手番側の視点・相手側の視点の 2 通り作る。

- 先手の視点：  先手玉の升 × 1548 ＋ BonaPiece
- 後手の視点：  盤を180度回して先後を入れ替える。玉の升は 80 − 後手玉の升、BonaPiece は FLIP_BP で反転

学習（PyTorch の EmbeddingBag）にそのまま渡せるよう、全局面の番号を 1 列に並べ、
各局面の始まりの位置（offsets）を一緒に返す。
"""

import queue
import threading

import numpy as np

from . import constants as C
from .records import (FLAG_BEST_CAPTURE, FLAG_HAS_SCORE, FLAG_IN_CHECK, FLAG_LAST_CAPTURE, FLAG_MEAN_RESULT,
                      MEAN_RESULT_SCALE, open_records)

# 駒の点数（エンジンの eval.rs と同じ）。「駒の点数での形勢判断」と比べるために使う
PIECE_VALUE = np.array([0, 90, 315, 405, 495, 855, 990, 540, 0, 540, 540, 540, 540, 945, 1395, 0], dtype=np.int64)
HAND_VALUE = np.array([90, 315, 405, 495, 540, 855, 990], dtype=np.int64)  # 歩 香 桂 銀 金 角 飛


def material_eval(recs):
    """手番側から見た駒の点数（段階1の評価関数と同じ）。"""
    board = np.asarray(recs["board"]).astype(np.int64)
    v = PIECE_VALUE[board & 15] * np.where(board & 16, -1, 1) * (board != 0)
    hand = np.asarray(recs["hand"]).astype(np.int64)
    m = v.sum(axis=1) + (hand[:, 0] * HAND_VALUE).sum(axis=1) - (hand[:, 1] * HAND_VALUE).sum(axis=1)
    return np.where(np.asarray(recs["stm"]) == 0, m, -m)


def targets(recs, lam):
    """正解（手番側の勝ちやすさ 0〜1）。
    段階2：勝ち=1、負け=0、引き分け=0.5（λ=0）。同じ局面が何局かに出ていれば、その平均
    段階3：λ × 勝率(探索の評価値) ＋ (1−λ) × 勝敗（評価値がある局面だけ）"""
    flags = np.asarray(recs["flags"])
    score = np.asarray(recs["score"]).astype(np.float32)
    result = np.where((flags & FLAG_MEAN_RESULT) != 0, score / MEAN_RESULT_SCALE, np.asarray(recs["result"]))
    wdl = (result.astype(np.float32) + 1.0) / 2.0
    if lam <= 0:
        return wdl
    has = (flags & FLAG_HAS_SCORE) != 0
    wr = 1.0 / (1.0 + np.exp(-score / C.EVAL_SCALE))
    return np.where(has, lam * wr + (1.0 - lam) * wdl, wdl).astype(np.float32)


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


class RecordSet:
    """局面ファイル（複数可）と、使う局面の番号。"""

    def __init__(self, paths, skip_in_check=True, skip_captures=False, min_ply=0, limit=None):
        if isinstance(paths, (str, bytes)) or not hasattr(paths, "__iter__"):
            paths = [paths]
        parts = [open_records(p) for p in paths]
        self.recs = parts[0] if len(parts) == 1 else np.concatenate([np.asarray(p) for p in parts])
        mask = np.ones(len(self.recs), dtype=bool)
        if skip_in_check:
            mask &= (np.asarray(self.recs["flags"]) & FLAG_IN_CHECK) == 0
        if skip_captures:
            # 駒の取り合いの途中は、駒の損得が落ち着いておらず、静的な評価の正解にしにくい
            mask &= (np.asarray(self.recs["flags"]) & (FLAG_LAST_CAPTURE | FLAG_BEST_CAPTURE)) == 0
        if min_ply:
            mask &= np.asarray(self.recs["ply"]) > min_ply
        self.index = np.nonzero(mask)[0]
        if limit is not None and limit < len(self.index):
            # 確認用は先頭から決まった数だけ（毎回同じ局面で比べるため、ランダムに選ばない）
            self.index = self.index[np.linspace(0, len(self.index) - 1, limit).astype(np.int64)]

    def __len__(self):
        return len(self.index)

    def batches(self, batch_size, shuffle, seed=0, epoch=0, start_batch=0, epoch_size=None):
        n = len(self.index)
        order = self.index
        if shuffle:
            rng = np.random.default_rng([seed, epoch])
            order = self.index[rng.permutation(n)]
        if epoch_size:
            order = order[:epoch_size]
        for b in range(start_batch, (len(order) + batch_size - 1) // batch_size):
            idx = np.sort(order[b * batch_size:(b + 1) * batch_size])  # 並べてから読むとファイルの読み出しが速い
            yield b, self.recs[idx]


def to_torch(recs, device, lam=0.0):
    import torch
    f = halfkp_batch(recs)
    out = {k: torch.from_numpy(f[k]).to(device, non_blocking=True) for k in ("us", "them", "us_p", "them_p", "offsets")}
    out["target"] = torch.from_numpy(targets(recs, lam)).to(device, non_blocking=True)
    out["result"] = torch.from_numpy(np.asarray(recs["result"]).astype(np.float32)).to(device, non_blocking=True)
    return out


def prefetch(iterator, device, lam, depth=3):
    """特徴量の計算を裏のスレッドで先に進める。"""
    q = queue.Queue(maxsize=depth)
    sentinel = object()

    def work():
        try:
            for b, recs in iterator:
                q.put((b, to_torch(recs, device, lam)))
        except Exception as e:  # 裏で起きたエラーは表に渡す
            q.put(e)
        q.put(sentinel)

    t = threading.Thread(target=work, daemon=True)
    t.start()
    while True:
        item = q.get()
        if item is sentinel:
            return
        if isinstance(item, Exception):
            raise item
        yield item
