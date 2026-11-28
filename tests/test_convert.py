"""棋譜変換：使う対局・除く対局の判断、局面の選び方、対局単位の分け方、再現性。"""

import csv
import json
import random

import cshogi
import numpy as np
from cshogi import KIF

from nnue.convert import main as convert_main
from nnue.records import FLAG_IN_CHECK, open_records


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


def test_convert_is_reproducible(tmp_path):
    kifu = tmp_path / "kifu"
    build_corpus(kifu)
    a, b = tmp_path / "a", tmp_path / "b"
    convert_main(["--input", str(kifu), "--out", str(a), "--workers", "2"])
    convert_main(["--input", str(kifu), "--out", str(b), "--workers", "1"])
    for split in ("train", "val", "test"):
        assert (a / f"{split}.bin").read_bytes() == (b / f"{split}.bin").read_bytes()
