"""指し手・評価値の日本語の表記。"""

import re

import cshogi
from cshogi import KIF

_PAREN = re.compile(r"\(\d+\)$")


def move_to_ja(move, prev_move=None, turn=None):
    """cshogi の指し手 → 「▲７六歩」。turn は指す側（0 = 先手）。"""
    s = _PAREN.sub("", KIF.move_to_kif(move, prev_move))
    s = s.replace("　", "")
    if turn is None:
        return s
    return ("▲" if turn == 0 else "△") + s


def pv_to_ja(board, pv, limit=12):
    """読み筋（USI の手の一覧）→ 日本語。盤を複製して 1 手ずつ進めながら直す。"""
    b = board.copy()
    out = []
    prev = b.peek() if b.move_number > 1 and list(b.history) else None
    for u in pv[:limit]:
        m = b.move_from_usi(u)
        if not m or not b.is_legal(m):
            break
        out.append(move_to_ja(m, prev, b.turn))
        b.push(m)
        prev = m
    return " ".join(out)


def score_text(cp=None, mate=None, turn=0):
    """手番側から見た評価値 → 先手から見た表記（「+123」「先手勝ち（5手詰め）」）。"""
    if mate is not None:
        # 手番側の詰み（正）・詰まされ（負）を先手から見る
        sign = 1 if (mate > 0) == (turn == 0) else -1
        who = "先手" if sign > 0 else "後手"
        return f"{who}の勝ち（{abs(mate)}手詰め）"
    if cp is None:
        return "—"
    v = cp if turn == 0 else -cp
    return f"{v:+d}"


def black_score(cp=None, mate=None, turn=0):
    """先手から見た評価値（グラフ用、詰みは ±30000）。"""
    if mate is not None:
        v = 30000 - abs(mate) if mate > 0 else -30000 + abs(mate)
    elif cp is None:
        return None
    else:
        v = cp
    return v if turn == 0 else -v


def win_rate(v):
    """先手から見た評価値 → 先手の勝率（エンジンと同じ式、600 で割る）。"""
    import math
    return 1.0 / (1.0 + math.exp(-max(min(v, 6000), -6000) / 600.0))


HAND_NAMES = ["歩", "香", "桂", "銀", "金", "角", "飛"]
PIECE_KANJI = {1: "歩", 2: "香", 3: "桂", 4: "銀", 5: "角", 6: "飛", 7: "金", 8: "玉",
               9: "と", 10: "杏", 11: "圭", 12: "全", 13: "馬", 14: "龍"}
