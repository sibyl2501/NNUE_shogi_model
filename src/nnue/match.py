"""エンジンどうしの対局で強さを比べる（比較・記録）。

    python -m nnue.match --eval1 models/nnue/gen2.bin --eval2 models/nnue/gen1.bin --games 400 --nodes 100000

強さの測り方（設計案の「検証とテスト」）
- 1手あたりの探索局面数（--nodes）をそろえる。時間でそろえると Mac の混み具合で結果がぶれるため
- 同じ開始局面で先後を入れ替えて 2 局ずつ指す（開始局面の有利不利を打ち消すため）
- 勝率をレート差（Elo）と 95% の範囲で出す。--sprt を付けると、差がはっきりした時点で打ち切る

勝敗の判定は cshogi を「答え合わせの基準」にして行う（エンジン自身の判定は信用しない）：
- bestmove resign → 負け／bestmove win → 入玉宣言の条件を満たしていれば勝ち、でなければ負け
- 反則手 → 負け／指す手がない（詰み）→ 負け
- 同一局面 4 回 → 千日手。連続王手で 4 回目にした側は負け／--max-moves 手で引き分け

各対局の棋譜を CSA 形式で保存するので、そのまま nnue.convert で学習データにもできる。
"""

import argparse
import json
import math
import os
import random
import sys
import threading
import time
from pathlib import Path

import cshogi

from .usi_client import EngineError, UsiEngine

DEFAULT_ENGINE = str(Path(__file__).resolve().parents[2] / "engine" / "target" / "release" / "shogi-nnue-engine")


def elo_from_score(s):
    s = min(max(s, 1e-6), 1 - 1e-6)
    return -400.0 * math.log10(1.0 / s - 1.0)


def score_from_elo(e):
    return 1.0 / (1.0 + 10 ** (-e / 400.0))


def summarize(w, d, l):
    """勝ち・引き分け・負けから、勝率・レート差・95% の範囲を出す（引き分けは 0.5 勝）。"""
    n = w + d + l
    if n == 0:
        return {"games": 0}
    s = (w + 0.5 * d) / n
    var = (w * (1 - s) ** 2 + d * (0.5 - s) ** 2 + l * (0 - s) ** 2) / n
    se = math.sqrt(var / n) if n > 1 else 0.5
    lo, hi = max(s - 1.96 * se, 1e-6), min(s + 1.96 * se, 1 - 1e-6)
    return {"games": n, "win": w, "draw": d, "loss": l, "score": round(s, 4),
            "elo": round(elo_from_score(s), 1), "elo_95": [round(elo_from_score(lo), 1), round(elo_from_score(hi), 1)],
            "score_95": [round(lo, 4), round(hi, 4)]}


def sprt_llr(w, d, l, elo0, elo1):
    """SPRT の対数尤度比（正規近似。cutechess / fishtest と同じ考え方）。"""
    n = w + d + l
    if n == 0:
        return 0.0
    s = (w + 0.5 * d) / n
    var = (w * (1 - s) ** 2 + d * (0.5 - s) ** 2 + l * (0 - s) ** 2) / n
    if var <= 0:
        return 0.0
    s0, s1 = score_from_elo(elo0), score_from_elo(elo1)
    return (s1 - s0) * (2 * s - s0 - s1) * n / (2 * var)


def make_openings(path, pairs, random_moves, seed):
    """開始局面の一覧：(元の局面の SFEN, そこからの手順 USI の一覧)。
    手順も棋譜に残すので、平手から始めれば棋譜も「平手の対局」になり、そのまま学習データに使える。"""
    rng = random.Random(seed)
    lines = []
    if path:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                lines.append(line)
    out = []
    for i in range(pairs):
        b = cshogi.Board()
        base = b.sfen()
        moves = []
        if lines:
            line = lines[i % len(lines)] if len(lines) >= pairs else rng.choice(lines)
            if line.startswith("startpos"):
                t = line.split()
                moves = t[2:] if len(t) > 2 and t[1] == "moves" else []
            else:
                sfen = line[5:].strip() if line.startswith("sfen") else line
                parts = sfen.split(" moves ")
                b.set_sfen(parts[0])
                base = b.sfen()
                moves = parts[1].split() if len(parts) > 1 else []
        for u in moves:
            b.push_usi(u)
        for _ in range(random_moves):
            ms = list(b.legal_moves)
            if not ms:
                break
            m = rng.choice(ms)
            moves.append(cshogi.move_to_usi(m))
            b.push(m)
        out.append((base, moves))
    return out


def play_game(eng_black, eng_white, start_sfen, go_kwargs, max_moves, opening_moves=()):
    """1局指す。返り値：(先手から見た結果 1/0/-1, 終局理由, 指し手(USI)の一覧。序盤の手順を含む)。"""
    board = cshogi.Board(start_sfen)
    moves = []
    counts = {board.zobrist_hash(): 1}
    for u in opening_moves:
        board.push_usi(u)
        moves.append(u)
        k = board.zobrist_hash()
        counts[k] = counts.get(k, 0) + 1
    for e in (eng_black, eng_white):
        e.new_game()
    while True:
        if len(moves) >= max_moves:
            return 0, "%JISHOGI", moves
        stm = board.turn
        eng = eng_black if stm == 0 else eng_white
        sign = 1 if stm == 0 else -1
        pos = f"sfen {start_sfen}" + (" moves " + " ".join(moves) if moves else "")
        try:
            r = eng.go(pos, **go_kwargs)
        except EngineError as e:
            print(f"エンジンの応答がありません: {e}", file=sys.stderr)
            return -sign, "%TIME_UP", moves
        if r.bestmove == "resign":
            return -sign, "%TORYO", moves
        if r.bestmove == "win":
            return (sign, "%KACHI", moves) if board.is_nyugyoku() else (-sign, "%ILLEGAL_MOVE", moves)
        m = board.move_from_usi(r.bestmove)
        if not m or not board.is_legal(m):
            return -sign, "%ILLEGAL_MOVE", moves
        board.push(m)
        moves.append(r.bestmove)
        if board.is_game_over():
            # 指す手がない（詰み）。打ち歩詰めは is_legal で弾かれているので、ここは正しい詰み
            return sign, "%TORYO", moves
        k = board.zobrist_hash()
        counts[k] = counts.get(k, 0) + 1
        if counts[k] >= 4:
            rep = board.is_draw(len(moves) + 1)
            if rep == cshogi.REPETITION_WIN:  # 手番側（今指された側）の勝ち＝連続王手した側の負け
                return -sign, "%ILLEGAL_MOVE", moves
            if rep == cshogi.REPETITION_LOSE:
                return sign, "%ILLEGAL_MOVE", moves
            return 0, "%SENNICHITE", moves


def write_csa(path, start_sfen, moves, names, endgame):
    b = cshogi.Board(start_sfen)
    lines = ["V2.2", f"N+{names[0]}", f"N-{names[1]}"]
    lines.append(b.csa_pos().rstrip("\n"))
    for u in moves:
        m = b.move_from_usi(u)
        lines.append(("+" if b.turn == 0 else "-") + cshogi.move_to_csa(m))
        b.push(m)
    lines.append(endgame)
    tmp = Path(str(path) + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="エンジンどうしで対局して強さを比べる")
    ap.add_argument("--engine1", default=DEFAULT_ENGINE)
    ap.add_argument("--engine2", default=DEFAULT_ENGINE)
    ap.add_argument("--eval1", default="none", help="1 番目の評価関数ファイル（none で駒の点数）")
    ap.add_argument("--eval2", default="none")
    ap.add_argument("--name1", default=None)
    ap.add_argument("--name2", default=None)
    ap.add_argument("--games", type=int, default=100, help="対局数（2局で1組。奇数なら切り上げ）")
    ap.add_argument("--nodes", type=int, default=None, help="1手あたりの探索局面数（そろえて比べる）")
    ap.add_argument("--nodes2", type=int, default=None, help="2 番目だけ局面数を変える（ハンデ戦）")
    ap.add_argument("--byoyomi", type=int, default=None, help="1手あたりの秒読み（ミリ秒）")
    ap.add_argument("--depth", type=int, default=None)
    ap.add_argument("--openings", default=None, help="開始局面ファイル（1行に1局面）")
    ap.add_argument("--random-moves", type=int, default=6, help="開始局面からランダムに指す手数")
    ap.add_argument("--max-moves", type=int, default=320)
    ap.add_argument("--hash", type=int, default=64)
    ap.add_argument("--concurrency", type=int, default=1, help="同時に指す対局の数")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=None, help="結果と棋譜（CSA）を保存するフォルダ")
    ap.add_argument("--sprt", nargs=2, type=float, metavar=("ELO0", "ELO1"), default=None,
                    help="SPRT で打ち切る（例 --sprt 0 35）。α=β=0.05")
    args = ap.parse_args(argv)
    if args.nodes is None and args.byoyomi is None and args.depth is None:
        args.nodes = 20000

    names = [args.name1 or Path(args.eval1).stem, args.name2 or Path(args.eval2).stem]
    if names[0] == names[1]:
        names = [names[0] + "_1", names[1] + "_2"]
    out = Path(args.out) if args.out else None
    if out:
        (out / "kifu").mkdir(parents=True, exist_ok=True)
    pairs = (args.games + 1) // 2
    openings = make_openings(args.openings, pairs, args.random_moves, args.seed)
    tasks = [(i, j) for i in range(pairs) for j in range(2)]
    lock = threading.Lock()
    stats = {"w": 0, "d": 0, "l": 0}
    results = []
    stop = threading.Event()
    lower, upper = math.log(0.05 / 0.95), math.log(0.95 / 0.05)

    def worker(wid):
        opts = lambda ev: {"USI_Hash": args.hash, "EvalFile": ev if ev and ev != "none" else "<empty>"}
        e1 = UsiEngine(args.engine1, opts(args.eval1))
        e2 = UsiEngine(args.engine2, opts(args.eval2))
        for ln in e1.log + e2.log:
            if "error" in ln:
                print(ln, file=sys.stderr)
        try:
            while not stop.is_set():
                with lock:
                    if not tasks:
                        return
                    pair, swap = tasks.pop(0)
                sfen, opening_moves = openings[pair]
                k1 = {"nodes": args.nodes, "byoyomi": args.byoyomi, "depth": args.depth}
                k2 = dict(k1, nodes=args.nodes2 or args.nodes)
                # swap=0：エンジン1が先手、swap=1：エンジン2が先手
                black, white = (e1, e2) if swap == 0 else (e2, e1)

                class Both:  # 手番ごとに go の条件を変えるための薄い包み
                    def __init__(self, e, kw):
                        self.e, self.kw = e, kw

                    def new_game(self):
                        self.e.new_game()

                    def go(self, pos, **_):
                        return self.e.go(pos, **self.kw)

                bk = k1 if swap == 0 else k2
                wk = k2 if swap == 0 else k1
                res_black, reason, moves = play_game(Both(black, bk), Both(white, wk), sfen, {}, args.max_moves,
                                                     opening_moves)
                res1 = res_black if swap == 0 else -res_black
                with lock:
                    stats["w" if res1 > 0 else "d" if res1 == 0 else "l"] += 1
                    g = {"pair": pair, "engine1_black": swap == 0, "result_engine1": res1, "reason": reason,
                         "moves": len(moves), "start": sfen, "opening": list(opening_moves)}
                    results.append(g)
                    if out:
                        nm = (names[0], names[1]) if swap == 0 else (names[1], names[0])
                        write_csa(out / "kifu" / f"{pair:05d}_{swap}.csa", sfen, moves, nm, reason)
                        with open(out / "results.jsonl", "a", encoding="utf-8") as f:
                            f.write(json.dumps(g, ensure_ascii=False) + "\n")
                    s = summarize(stats["w"], stats["d"], stats["l"])
                    msg = f"[{s['games']}] {names[0]} {stats['w']}勝 {stats['d']}分 {stats['l']}敗  勝率 {s['score']:.3f}  Elo {s['elo']:+.0f} {s['elo_95']}"
                    if args.sprt:
                        llr = sprt_llr(stats["w"], stats["d"], stats["l"], *args.sprt)
                        msg += f"  LLR {llr:+.2f} [{lower:.2f}, {upper:.2f}]"
                        if llr <= lower or llr >= upper:
                            stop.set()
                    print(msg, flush=True)
        finally:
            e1.quit()
            e2.quit()

    t0 = time.time()
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(max(1, args.concurrency))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    s = summarize(stats["w"], stats["d"], stats["l"])
    s.update({"engine1": names[0], "engine2": names[1], "nodes": args.nodes, "nodes2": args.nodes2,
              "byoyomi": args.byoyomi, "depth": args.depth, "seconds": round(time.time() - t0, 1)})
    if args.sprt:
        llr = sprt_llr(stats["w"], stats["d"], stats["l"], *args.sprt)
        s["sprt"] = {"elo0": args.sprt[0], "elo1": args.sprt[1], "llr": round(llr, 3),
                     "result": "H1（強くなった）" if llr >= upper else "H0（強くなっていない）" if llr <= lower else "未決定"}
    reasons = {}
    for g in results:
        reasons[g["reason"]] = reasons.get(g["reason"], 0) + 1
    s["reasons"] = reasons
    print(json.dumps(s, ensure_ascii=False, indent=2))
    if out:
        tmp = out / "summary.json.tmp"
        tmp.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, out / "summary.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
