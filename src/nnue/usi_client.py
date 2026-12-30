"""USI エンジンを Python から動かす小さな道具（対局・強さの比較・棋譜解析で使う）。

cshogi.usi.Engine でも同じことはできるが、
- 応答の待ち時間に上限をつけたい（エンジンが固まってもアプリが止まらないように）
- info の評価値と読み筋を取り出したい
ので、必要な分だけ自前で持つ。エンジンは毎手起動し直さず、ずっと動かし続ける
（評価関数ファイル約64MB の読み込みと置換表の準備に時間がかかるため）。

将棋AI Studio に組み込むための「対局相手」と「解析役」（F-12）。

今のアプリの Player と同じく `choose(盤面)` で手を返すので、対局・比較の仕組みをそのまま使える。

    from nnue.usi_client import EnginePlayer
    player = EnginePlayer(eval_file="models/nnue/gen1.bin", byoyomi=1000)
    move = player.choose(board)            # cshogi.Board → cshogi の指し手（int）
    player.last_result.score_cp            # 考えた評価値（手番側から見た値）
    player.close()

- エンジンは毎手起動し直さず、ずっと動かし続ける（評価関数の読み込みに時間がかかるため）
- go は応答を待つ（長いと数秒）。画面を固まらせないよう、アプリ側では今の AI 思考と同じく
  裏のスレッドから呼ぶこと
- 評価関数ファイルがないときは、エンジンが駒の点数で動く（棋譜解析は今の駒の点数のまま使える）
"""

from __future__ import annotations

import queue
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import cshogi

DEFAULT_ENGINE = str(Path(__file__).resolve().parents[2] / "engine" / "target" / "release" / "shogi-nnue-engine")


class EngineError(RuntimeError):
    pass


@dataclass
class GoResult:
    bestmove: str
    ponder: str | None = None
    score_cp: int | None = None
    mate: int | None = None
    depth: int = 0
    nodes: int = 0
    pv: list = field(default_factory=list)
    elapsed_ms: float = 0.0
    multipv: dict = field(default_factory=dict)  # 番号 → (score_cp, mate, pv)

    def score_for_display(self):
        """詰みは ±30000 として扱った評価値（手番側から見て）"""
        if self.mate is not None:
            return 30000 - abs(self.mate) if self.mate > 0 else -30000 + abs(self.mate)
        return self.score_cp


def parse_info(line):
    """info 行から depth / nodes / score / pv / multipv を取り出す。"""
    t = line.split()
    out = {}
    i = 1
    while i < len(t):
        k = t[i]
        if k in ("depth", "seldepth", "nodes", "nps", "time", "hashfull", "multipv") and i + 1 < len(t):
            try:
                out[k] = int(t[i + 1])
            except ValueError:
                pass
            i += 2
        elif k == "score" and i + 2 < len(t):
            if t[i + 1] == "cp":
                out["cp"] = int(t[i + 2])
            elif t[i + 1] == "mate":
                v = t[i + 2]
                out["mate"] = int(v) if v.lstrip("+-").isdigit() else (1 if v.startswith("+") else -1)
            i += 3
            if i < len(t) and t[i] in ("lowerbound", "upperbound"):
                i += 1
        elif k == "pv":
            out["pv"] = t[i + 1:]
            break
        elif k == "string":
            break
        else:
            i += 1
    return out


class UsiEngine:
    def __init__(self, path, options=None, cwd=None, startup_timeout=60.0):
        self.path = str(path)
        self.proc = subprocess.Popen([self.path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, bufsize=1, cwd=cwd)
        self.lines = queue.Queue()
        self.log = []  # info string などの記録（エラーの理由を伝えるため）
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.name = None
        self.send("usi")
        for line in self._until("usiok", startup_timeout):
            if line.startswith("id name "):
                self.name = line[8:]
        for k, v in (options or {}).items():
            self.setoption(k, v)
        self.isready(startup_timeout)

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.rstrip("\n"))
        self.lines.put(None)

    def send(self, line):
        if self.proc.poll() is not None:
            raise EngineError(f"エンジンが終了しています（{self.path}）")
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def _until(self, prefix, timeout):
        deadline = time.monotonic() + timeout
        while True:
            remain = deadline - time.monotonic()
            if remain <= 0:
                raise EngineError(f"'{prefix}' の応答が {timeout} 秒以内に来ません")
            try:
                line = self.lines.get(timeout=remain)
            except queue.Empty:
                continue
            if line is None:
                raise EngineError("エンジンが応答の途中で終了しました")
            if line.startswith("info string"):
                self.log.append(line)
            yield line
            if line.startswith(prefix):
                return

    def setoption(self, name, value):
        self.send(f"setoption name {name} value {value}")

    def isready(self, timeout=60.0):
        self.send("isready")
        for _ in self._until("readyok", timeout):
            pass

    def new_game(self):
        self.send("usinewgame")

    def go(self, position, nodes=None, depth=None, byoyomi=None, movetime=None, btime=None, wtime=None,
           binc=None, winc=None, timeout=None, on_info=None):
        """position は「startpos moves ...」や「sfen ... moves ...」。bestmove を待って結果を返す。
        on_info を渡すと、考えている途中の info を受け取るたびに on_info(parse_info の結果) を呼ぶ
        （画面に評価値と読み筋を出し続けるため）。"""
        self.send(f"position {position}")
        parts = ["go"]
        for k, v in (("btime", btime), ("wtime", wtime), ("binc", binc), ("winc", winc), ("byoyomi", byoyomi),
                     ("movetime", movetime), ("nodes", nodes), ("depth", depth)):
            if v is not None:
                parts += [k, str(int(v))]
        if timeout is None:
            budget = sum(int(v) for v in (byoyomi, movetime) if v) / 1000 + (max(btime or 0, wtime or 0)) / 1000
            timeout = 30.0 + budget * 2
        t0 = time.monotonic()
        self.send(" ".join(parts))
        res = GoResult(bestmove="")
        for line in self._until("bestmove", timeout):
            if line.startswith("info") and not line.startswith("info string"):
                d = parse_info(line)
                if on_info is not None:
                    on_info(d)
                k = d.get("multipv", 1)
                if "pv" in d:
                    res.multipv[k] = (d.get("cp"), d.get("mate"), d["pv"])
                if k == 1:
                    res.depth = d.get("depth", res.depth)
                    if "cp" in d or "mate" in d:
                        res.score_cp, res.mate = d.get("cp"), d.get("mate")
                    if "pv" in d:
                        res.pv = d["pv"]
                res.nodes = d.get("nodes", res.nodes)
            elif line.startswith("bestmove"):
                t = line.split()
                res.bestmove = t[1] if len(t) > 1 else "resign"
                if len(t) >= 4 and t[2] == "ponder":
                    res.ponder = t[3]
        res.elapsed_ms = (time.monotonic() - t0) * 1000
        return res

    def stop(self):
        self.send("stop")

    def quit(self):
        try:
            self.send("quit")
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.quit()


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
