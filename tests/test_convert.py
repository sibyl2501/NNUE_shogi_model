"""棋譜変換：使う対局・除く対局の判断、局面の選び方、対局単位の分け方、再現性。"""

import csv
import json
import random
import tempfile

import cshogi
import numpy as np
from cshogi import KIF

from nnue.convert import main as convert_main
from nnue.dataset import RecordSet, targets
from nnue.records import (FLAG_BEST_CAPTURE, FLAG_HAS_SCORE, FLAG_IN_CHECK, FLAG_LAST_CAPTURE, FLAG_MEAN_RESULT,
                          RECORD_DTYPE, open_records, write_records)


def random_game(seed, n=80):
    rng = random.Random(seed)
    b = cshogi.Board()
    moves = []
    for _ in range(n):
        ms = list(b.legal_moves)
        if not ms:
            break
        m = rng.choice(ms)
        b.push(m)
        moves.append(m)
    return moves


def write_csa(path, moves, endgame, start=None):
    b = cshogi.Board(start) if start else cshogi.Board()
    lines = ["V2.2", "N+a", "N-b", b.csa_pos().rstrip("\n")]
    for m in moves:
        lines.append(("+" if b.turn == 0 else "-") + cshogi.move_to_csa(m))
        b.push(m)
    lines.append(endgame)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_kif(path, moves, reason):
    e = KIF.Exporter(str(path))
    e.header(["先手", "後手"])
    for m in moves:
        e.move(m)
    e.end(reason)
    e.close()


def build_corpus(d):
    d.mkdir()
    for i in range(12):
        write_csa(d / f"ok{i}.csa", random_game(i), "%TORYO")
    for i in range(4):
        write_kif(d / f"ok{i}.kif", random_game(100 + i), "resign")
    write_csa(d / "timeup.csa", random_game(50), "%TIME_UP")
    write_csa(d / "chudan.csa", random_game(51), "%CHUDAN")
    write_csa(d / "sennichite.csa", random_game(52), "%SENNICHITE")
    write_kif(d / "jishogi.kif", random_game(53), "draw")
    write_csa(d / "handicap.csa", random_game(54, 0), "%TORYO", start="lnsgkgsnl/1r7/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL w - 1")
    (d / "broken.csa").write_text("this is not a kifu\n+9999XX\n", encoding="utf-8")


def test_convert_filters_and_splits(tmp_path):
    kifu = tmp_path / "kifu"
    build_corpus(kifu)
    out = tmp_path / "out"
    assert convert_main(["--input", str(kifu), "--out", str(out), "--workers", "1", "--val-ratio", "0.2", "--test-ratio", "0.2"]) == 0
    s = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert sum(s["games_used"].values()) == 16
    reasons = [r["reason"] for r in csv.DictReader(open(out / "excluded.csv", encoding="utf-8"))]
    assert any("TIME_UP" in r for r in reasons)
    assert any("CHUDAN" in r for r in reasons)
    assert any("千日手" in r for r in reasons)
    assert any("JISHOGI" in r for r in reasons), reasons  # KIF の持将棋は千日手と区別する
    assert any("平手ではない" in r for r in reasons)
    total = 0
    for split in ("train", "val", "test"):
        r = open_records(out / f"{split}.bin")
        total += len(r)
        if len(r):
            assert (r["ply"] > 16).all()
            assert ((r["flags"] & FLAG_IN_CHECK) == 0).all()
            assert set(np.unique(r["result"])) <= {-1, 1}
    assert total == sum(s["positions"].values()) > 0


def test_convert_result_signs(tmp_path):
    # 先手が投了した対局（後手の勝ち）：先手番の局面は -1、後手番の局面は +1
    kifu = tmp_path / "k"
    kifu.mkdir()
    moves = random_game(7, 60)  # 60 手指して先手番 → 先手の投了
    assert len(moves) == 60
    write_csa(kifu / "g.csa", moves, "%TORYO")
    out = tmp_path / "o"
    convert_main(["--input", str(kifu), "--out", str(out), "--workers", "1", "--val-ratio", "0", "--test-ratio", "0", "--no-dedup"])
    r = open_records(out / "train.bin")
    assert len(r) > 0
    assert (r["result"][r["stm"] == 0] == -1).all()
    assert (r["result"][r["stm"] == 1] == 1).all()


def test_duplicate_positions_get_mean_result(tmp_path):
    # 同じ手順の 3 局（先手の 1 勝 2 敗）と、別の 1 局。確認用に入った対局の勝敗は混ぜない
    kifu = tmp_path / "k"
    kifu.mkdir()
    same, other = random_game(7, 61), random_game(8, 60)
    write_csa(kifu / "a.csa", same[:60], "%TORYO")  # 60 手で先手番の投了 → 後手の勝ち
    write_csa(kifu / "b.csa", same[:61], "%TORYO")  # 61 手で後手番の投了 → 先手の勝ち
    write_csa(kifu / "c.csa", same[:60], "%TORYO")
    write_csa(kifu / "d.csa", other, "%TORYO")
    out = tmp_path / "o"
    convert_main(["--input", str(kifu), "--out", str(out), "--workers", "1", "--val-ratio", "0", "--test-ratio", "0"])
    r = open_records(out / "train.bin")
    s = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    avg = (r["flags"] & FLAG_MEAN_RESULT) != 0
    assert 0 < avg.sum() == s["averaged_positions"]["train"] < len(r)
    sign = np.where(r["stm"] == 0, 1, -1)
    assert np.allclose(targets(r, 0.0)[avg], np.where(sign[avg] == 1, 1 / 3, 2 / 3), atol=1e-4)
    assert (r["result"][avg] == -sign[avg]).all()
    assert np.allclose(targets(r, 0.7), targets(r, 0.0))  # 平均を探索の評価値と取り違えない
    assert set(targets(r, 0.0)[~avg]) <= {0.0, 1.0}


def test_skip_captures():
    recs = np.zeros(4, dtype=RECORD_DTYPE)
    recs["flags"] = [FLAG_HAS_SCORE, FLAG_HAS_SCORE | FLAG_LAST_CAPTURE, FLAG_HAS_SCORE | FLAG_BEST_CAPTURE, FLAG_IN_CHECK]
    with tempfile.TemporaryDirectory() as d:
        write_records(f"{d}/x.bin", recs)
        assert RecordSet([f"{d}/x.bin"]).index.tolist() == [0, 1, 2]
        assert RecordSet([f"{d}/x.bin"], skip_captures=True).index.tolist() == [0]


def test_convert_is_reproducible(tmp_path):
    kifu = tmp_path / "kifu"
    build_corpus(kifu)
    a, b = tmp_path / "a", tmp_path / "b"
    convert_main(["--input", str(kifu), "--out", str(a), "--workers", "2"])
    convert_main(["--input", str(kifu), "--out", str(b), "--workers", "1"])
    for split in ("train", "val", "test"):
        assert (a / f"{split}.bin").read_bytes() == (b / f"{split}.bin").read_bytes()
