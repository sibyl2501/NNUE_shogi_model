"""将棋AI Studio に組み込むための「対局相手」と「解析役」（F-12）。

今のアプリの Player と同じく `choose(盤面)` で手を返すので、対局・比較の仕組みをそのまま使える。

    from nnue.engine_player import EnginePlayer
    player = EnginePlayer(eval_file="models/nnue/gen1.bin", byoyomi=1000)
    move = player.choose(board)            # cshogi.Board → cshogi の指し手（int）
    player.last_result.score_cp            # 考えた評価値（手番側から見た値）
    player.close()

- エンジンは毎手起動し直さず、ずっと動かし続ける（評価関数の読み込みに時間がかかるため）
- go は応答を待つ（長いと数秒）。画面を固まらせないよう、アプリ側では今の AI 思考と同じく
  裏のスレッドから呼ぶこと
- 評価関数ファイルがないときは、エンジンが駒の点数で動く（棋譜解析は今の駒の点数のまま使える）
"""

import cshogi

from .match import DEFAULT_ENGINE
from .usi_client import UsiEngine


def board_to_position(board):
    """cshogi.Board → USI の position の文字列（千日手の判定のため、初期局面からの手順で渡す）。"""
    history = list(board.history)
    if not history:
        return "sfen " + board.sfen()
    b = board.copy()
    for _ in history:
        b.pop()
    moves = []
    for m in history:
        moves.append(cshogi.move_to_usi(m))
        b.push(m)
    return "sfen " + b.sfen() + " moves " + " ".join(moves)


class EnginePlayer:
    """NNUE エンジンの対局相手。byoyomi（ミリ秒）か nodes（局面数）のどちらかで考える長さを決める。"""

    def __init__(self, engine_path=DEFAULT_ENGINE, eval_file=None, byoyomi=1000, nodes=None,
                 hash_mb=256, multipv=1, name="NNUEエンジン"):
        opts = {"USI_Hash": hash_mb, "EvalFile": eval_file or "<empty>", "MultiPV": multipv}
        self.engine = UsiEngine(engine_path, opts)
        self.byoyomi = byoyomi
        self.nodes = nodes
        self.name = name
        self.last_result = None
        # 評価関数ファイルを読めなかったとき、その理由（アプリに表示する）
        self.warnings = [ln for ln in self.engine.log if "error" in ln]

    def new_game(self):
        self.engine.new_game()

    def think(self, board, byoyomi=None, nodes=None):
        kw = {}
        if nodes or (self.nodes and not byoyomi):
            kw["nodes"] = nodes or self.nodes
        else:
            kw["byoyomi"] = byoyomi or self.byoyomi
        self.last_result = self.engine.go(board_to_position(board), **kw)
        return self.last_result

    def choose(self, board):
        """手番の手を返す（cshogi の指し手）。投了なら None、入玉宣言なら "win"。"""
        r = self.think(board)
        if r.bestmove == "resign":
            return None
        if r.bestmove == "win":
            return "win"
        return board.move_from_usi(r.bestmove)

    def analyze(self, board, movetime_ms=500):
        """棋譜解析用：決まった時間だけ読み、先手から見た評価値と読み筋を返す。"""
        r = self.engine.go(board_to_position(board), movetime=movetime_ms)
        v = r.score_for_display()
        if v is not None and board.turn == 1:
            v = -v
        return {"score_black": v, "pv": r.pv, "bestmove": r.bestmove, "depth": r.depth}

    def close(self):
        self.engine.quit()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
