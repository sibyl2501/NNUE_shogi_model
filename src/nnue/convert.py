"""棋譜（KIF・CSA）→ 学習用の局面ファイル（F-09）。

    python -m nnue.convert --input 棋譜のフォルダ --out data/nnue/kifu1

使う対局（設計案の学習の手順 1）
- 平手で始まる対局だけ
- 勝敗がはっきりしている対局だけ：投了・詰み・入玉宣言（--draws をつけると千日手の引き分けも）
- 中断・手数上限（持将棋）・時間切れ・反則で終わった対局は除く。
  時間切れや反則では、局面の形勢と勝敗が食い違っていることが多いため。

使う局面（手順 2）
- 序盤の 16 手目までは除く（勝敗との関係が薄い）
- 王手がかかっている局面は除く（評価が落ち着かない）
- 駒の取り合いの途中（直前に駒を取られ、その升で取り返せる局面）は除く
- 同じ局面は 1 回だけ（序盤の定跡の局面ばかり増えるのを防ぐ）。勝敗は、その局面が出た対局の平均にする。
  1 局だけの勝敗より、その局面の勝ちやすさに近いため

分け方（手順 3）
- 対局単位で 学習用 90% ／ 確認用 5% ／ テスト用 5% に分ける。
  同じ対局の局面が学習とテストに混ざると、実力より良い結果が出てしまうため。
  分け方は棋譜のファイル名と対局番号から決めるので、何回実行しても同じになる。

出力
- train.bin / val.bin / test.bin（局面ファイル）
- summary.json（数の集計）、excluded.csv（除いた対局と理由）
"""

import argparse
import csv
import hashlib
import json
import multiprocessing
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from . import records as R

HIRATE = "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1"
KIFU_SUFFIXES = {".kif", ".kifu", ".csa"}

# 勝敗がはっきりしている終局理由（CSA の書き方。KIF は cshogi が CSA の書き方に直して返す）
DECISIVE_REASONS = {"%TORYO", "%TSUMI", "%KACHI"}  # 投了・詰み・入玉宣言
DRAW_REASONS = {"%SENNICHITE"}


def game_split(key, val_ratio, test_ratio):
    """対局を学習・確認・テストに振り分ける（何回実行しても同じになるよう、ハッシュで決める）。"""
    h = int.from_bytes(hashlib.sha1(key.encode("utf-8")).digest()[:8], "little") / 2 ** 64
    if h < test_ratio:
        return "test"
    if h < test_ratio + val_ratio:
        return "val"
    return "train"


def parse_kifu_file(path):
    """1 ファイルを読み、(対局の鍵, sfen, 手の列, 勝者, 終局理由) の一覧を返す。"""
    import cshogi
    from cshogi import CSA, KIF
    path = str(path)
    games = []
    if path.lower().endswith(".csa"):
        parsers = CSA.Parser.parse_file(path)
    else:
        parsers = [KIF.Parser.parse_file(path)]
    for i, p in enumerate(parsers):
        endgame = (getattr(p, "endgame", None) or "").strip()
        win = p.win
        moves = list(p.moves)
        if endgame.upper() == "%TSUMI" and not win:
            # CSA の %TSUMI は「最後の手で詰んだ」。cshogi は勝者を入れないので、手番から決める
            # （平手なら、手数が偶数のとき先手番 → 先手が詰まされた）
            win = 2 if len(moves) % 2 == 0 else 1
        if endgame.upper() == "%SENNICHITE" and not path.lower().endswith(".csa") and _kif_says_jishogi(path):
            # cshogi の KIF 読み込みは「持将棋」も千日手として返すので、ここで区別する
            endgame = "%JISHOGI"
        games.append((f"{path}#{i}", p.sfen, moves, win, endgame))
    return games


def _kif_says_jishogi(path):
    for enc in ("utf-8", "cp932"):
        try:
            with open(path, encoding=enc) as f:
                return "持将棋" in f.read()
        except UnicodeDecodeError:
            continue
    return False


def judge_game(sfen, win, endgame, allow_draws):
    """使う対局なら (先手から見た勝敗 1/0/-1, None)、使わないなら (None, 理由)。"""
    if " ".join(sfen.split()[:3]) != " ".join(HIRATE.split()[:3]):
        return None, "平手ではない"
    reason = endgame.upper()
    if reason in DECISIVE_REASONS:
        if win == 1:
            return 1, None
        if win == 2:
            return -1, None
        return None, f"勝者が分からない（{endgame}）"
    if reason in DRAW_REASONS:
        return (0, None) if allow_draws else (None, "千日手（--draws で使う）")
    if not reason:
        return None, "終局理由がない"
    return None, f"終局理由 {endgame}"


def game_positions(moves, result_black, min_ply):
    """対局の手を進めながら、使う局面の記録とハッシュを返す。"""
    import cshogi
    board = cshogi.Board()
    recs, keys = [], []
    stats = {"opening": 0, "check": 0, "exchange": 0}
    last_capture_sq = None
    for move in moves:
        if not board.is_legal(move):
            return None, None, stats, "棋譜に不正な手がある"
        ply = board.move_number
        if ply <= min_ply:
            stats["opening"] += 1
        elif board.is_check():
            stats["check"] += 1
        elif last_capture_sq is not None and any(
                cshogi.move_to(m) == last_capture_sq and not cshogi.move_is_drop(m) for m in board.legal_moves):
            # 直前に駒を取られ、その升で取り返せる：駒の取り合いの途中
            stats["exchange"] += 1
        else:
            result = result_black if board.turn == 0 else -result_black
            recs.append(R.record_from_board(board, move=R.encode_cshogi_move(move), result=result,
                                            last_capture=last_capture_sq is not None))
            keys.append(board.zobrist_hash())
        last_capture_sq = None if cshogi.move_is_drop(move) or board.piece(cshogi.move_to(move)) == 0 else cshogi.move_to(move)
        board.push(move)
    return recs, keys, stats, None


def process_file(args):
    """1 ファイルぶんの処理（別プロセスで動かす）。"""
    path, allow_draws, min_ply, val_ratio, test_ratio = args
    out = []
    try:
        games = parse_kifu_file(path)
    except Exception as e:  # 壊れた棋譜は飛ばして理由を残す
        return [(f"{path}#?", None, None, None, f"読めない棋譜: {type(e).__name__}: {e}", {}, None)]
    for key, sfen, moves, win, endgame in games:
        result, why = judge_game(sfen, win, endgame, allow_draws)
        if why:
            out.append((key, None, None, None, why, {}, None))
            continue
        recs, keys, stats, why = game_positions(moves, result, min_ply)
        if why:
            out.append((key, None, None, None, why, stats, None))
            continue
        split = game_split(key, val_ratio, test_ratio)
        arr = np.array(recs, dtype=R.RECORD_DTYPE) if recs else np.zeros(0, dtype=R.RECORD_DTYPE)
        out.append((key, split, arr, np.array(keys, dtype=np.uint64), None, stats, result))
    return out


def average_results(path, written, all_keys, all_results):
    """2 局以上に出た局面の勝敗を、平均に書き換える。書き換えた局面の数を返す。

    written は書き出した局面のハッシュ（ファイルの並び順）、all_* は重複も含むすべての局面のハッシュと勝敗。"""
    if len(written) == 0:
        return 0
    uniq, inv, counts = np.unique(all_keys, return_inverse=True, return_counts=True)
    means = np.bincount(inv, weights=all_results) / counts
    pos = np.searchsorted(uniq, written)
    rows = np.nonzero(counts[pos] > 1)[0]
    if len(rows) == 0:
        return 0
    mean = means[pos[rows]]
    recs = np.memmap(path, dtype=R.RECORD_DTYPE, mode="r+")
    recs["score"][rows] = np.rint(mean * R.MEAN_RESULT_SCALE).astype(np.int16)
    recs["result"][rows] = np.sign(mean).astype(np.int8)
    recs["flags"][rows] |= R.FLAG_MEAN_RESULT
    recs.flush()
    return len(rows)


def find_kifu(inputs):
    files = []
    for inp in inputs:
        p = Path(inp)
        if p.is_dir():
            files.extend(f for f in p.rglob("*") if f.suffix.lower() in KIFU_SUFFIXES and f.is_file())
        elif p.is_file():
            files.append(p)
        else:
            print(f"警告: {inp} が見つかりません", file=sys.stderr)
    return sorted(set(files))


def main(argv=None):
    ap = argparse.ArgumentParser(description="KIF・CSA の棋譜を学習用の局面ファイルに変換する")
    ap.add_argument("--input", nargs="+", required=True, help="棋譜のファイルかフォルダ（中を探す）")
    ap.add_argument("--out", required=True, help="出力フォルダ（train.bin / val.bin / test.bin を作る）")
    ap.add_argument("--min-ply", type=int, default=16, help="この手数までの序盤の局面は使わない（既定 16）")
    ap.add_argument("--draws", action="store_true", help="千日手の引き分けも使う（正解 0.5）")
    ap.add_argument("--val-ratio", type=float, default=0.05)
    ap.add_argument("--test-ratio", type=float, default=0.05)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--no-dedup", action="store_true", help="同じ局面を除かない")
    args = ap.parse_args(argv)

    files = find_kifu(args.input)
    if not files:
        print("棋譜が見つかりません", file=sys.stderr)
        return 1
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"{len(files)} 個の棋譜ファイルを読みます（{args.workers} プロセス）")

    writers = {s: R.RecordWriter(out_dir / f"{s}.bin") for s in ("train", "val", "test")}
    seen = set()
    # 勝敗の平均を出すための控え（分け方ごとに、すべての局面と書き出した局面）。
    # 学習用と確認用の対局の勝敗が混ざらないよう、分け方ごとに平均する
    all_keys, all_results, written = ({s: [] for s in writers} for _ in range(3))
    summary = {"files": len(files), "games_used": {"train": 0, "val": 0, "test": 0}, "games_excluded": 0,
               "exclude_reasons": {}, "positions": {"train": 0, "val": 0, "test": 0},
               "skipped_positions": {"opening": 0, "check": 0, "exchange": 0, "duplicate": 0}, "averaged_positions": {"train": 0, "val": 0, "test": 0},
               "min_ply": args.min_ply, "draws": args.draws, "results": {"black_win": 0, "draw": 0, "white_win": 0}}
    t0 = time.time()
    tasks = [(str(f), args.draws, args.min_ply, args.val_ratio, args.test_ratio) for f in files]
    with open(out_dir / "excluded.csv", "w", newline="", encoding="utf-8") as exf:
        exw = csv.writer(exf)
        exw.writerow(["game", "reason"])
        # 結果は入力の順に受け取る（重複を除く順番を毎回同じにして、結果を再現できるようにする）
        if args.workers > 1:
            # spawn にそろえる（Mac の既定と同じ。fork はスレッドのあるプロセスで固まることがある）
            pool = ProcessPoolExecutor(max_workers=args.workers, mp_context=multiprocessing.get_context("spawn"))
            results = pool.map(process_file, tasks, chunksize=16)
        else:
            pool = None
            results = map(process_file, tasks)
        done = 0
        for file_result in results:
            done += 1
            for key, split, arr, keys, why, stats, result_black in file_result:
                for k, v in stats.items():
                    summary["skipped_positions"][k] += v
                if why:
                    exw.writerow([key, why])
                    summary["games_excluded"] += 1
                    summary["exclude_reasons"][why.split("（")[0]] = summary["exclude_reasons"].get(why.split("（")[0], 0) + 1
                    continue
                if not args.no_dedup and len(arr):
                    # 1 局の中で同じ局面に戻ったときは、1 回と数える
                    first = np.unique(keys, return_index=True)[1]
                    all_keys[split].append(keys[first])
                    all_results[split].append(arr["result"][first])
                    keep = np.ones(len(arr), dtype=bool)
                    for i, k in enumerate(keys.tolist()):
                        if k in seen:
                            keep[i] = False
                        else:
                            seen.add(k)
                    summary["skipped_positions"]["duplicate"] += int((~keep).sum())
                    arr = arr[keep]
                    written[split].append(keys[keep])
                writers[split].add_many(arr)
                summary["games_used"][split] += 1
                summary["positions"][split] += len(arr)
                summary["results"]["black_win" if result_black > 0 else "white_win" if result_black < 0 else "draw"] += 1
            if done % 1000 == 0:
                print(f"  {done}/{len(files)} ファイル  局面 {sum(summary['positions'].values())}  ({time.time() - t0:.0f} 秒)")
        if pool:
            pool.shutdown()
    for w in writers.values():
        w.close()
    del seen  # 大きいので、平均の計算の前に手放す
    for s, w in writers.items():
        if written[s]:
            summary["averaged_positions"][s] = average_results(
                w.path, np.concatenate(written.pop(s)), np.concatenate(all_keys.pop(s)), np.concatenate(all_results.pop(s)))
    summary["seconds"] = round(time.time() - t0, 1)
    tmp = out_dir / "summary.json.tmp"
    tmp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out_dir / "summary.json")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
