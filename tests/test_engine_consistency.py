"""エンジン（Rust）の答えを照合する。

- 合法手生成：cshogi と一致するか（設計案の「正しさのテスト」：合法手の照合・perft）
- 特徴量：Python の計算と完全に同じ番号になるか

既定では数千局面で手早く確かめる。設計案どおり 10 万局面で確かめるときは
    NNUE_FULL_TEST=1 python -m pytest tests/test_engine_consistency.py
"""

import os

import cshogi
import numpy as np

from conftest import random_positions, run_engine_lines
from nnue import constants as C
from nnue.dataset import halfkp_batch, perspective_features
from nnue.records import record_from_board, record_to_sfen

FULL = os.environ.get("NNUE_FULL_TEST") == "1"


def test_legal_moves_match_cshogi(engine_path):
    games = 2000 if FULL else 150
    sfens = random_positions(games, seed=21, max_plies=250)
    if FULL:
        sfens = sfens[:100000]
    lines = run_engine_lines(engine_path, ["movelist"], sfens)
    assert len(lines) == len(sfens)
    for s, line in zip(sfens, lines):
        b = cshogi.Board(s)
        got, chk, nyu = [x.strip() for x in line.split("|")]
        exp = " ".join(sorted(cshogi.move_to_usi(m) for m in b.legal_moves))
        assert got == exp, f"合法手が違う: {s}"
        assert int(chk) == int(b.is_check()), f"王手の判定が違う: {s}"
        assert int(nyu) == int(b.is_nyugyoku()), f"入玉宣言の判定が違う: {s}"


def cshogi_perft(b, depth):
    if depth == 0:
        return 1
    n = 0
    for m in list(b.legal_moves):
        if depth == 1:
            n += 1
            continue
        b.push(m)
        n += cshogi_perft(b, depth - 1)
        b.pop()
    return n


def test_perft_matches_cshogi(engine_path):
    import subprocess
    sfens = ["lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1"]
    sfens += random_positions(6, seed=8, max_plies=120)[-3:]
    for s in sfens:
        depth = 3
        exp = cshogi_perft(cshogi.Board(s), depth)
        out = subprocess.run([engine_path, "perft", str(depth), s], capture_output=True, text=True, check=True).stdout
        assert int(out.split()[0]) == exp, s


def test_features_match_engine(engine_path):
    sfens = random_positions(60, seed=11)
    lines = run_engine_lines(engine_path, ["features"], sfens)
    recs = np.array([record_from_board(cshogi.Board(s)) for s in sfens])
    for s, line, r in zip(sfens, lines, recs):
        b, w = line.split("|")
        exp_b = sorted(int(x) for x in b.split())
        exp_w = sorted(int(x) for x in w.split())
        assert perspective_features(r, 0) == exp_b, s
        assert perspective_features(r, 1) == exp_w, s


def test_always_38_features_and_in_range():
    sfens = random_positions(30, seed=3)
    recs = np.array([record_from_board(cshogi.Board(s)) for s in sfens])
    f = halfkp_batch(recs)
    assert (f["counts"] == 38).all()
    for k in ("us", "them"):
        assert f[k].min() >= 0 and f[k].max() < C.HALFKP_DIMS
    for k in ("us_p", "them_p"):
        assert f[k].min() >= 1 and f[k].max() < C.FE_END


def test_record_sfen_roundtrip():
    for s in random_positions(20, seed=5):
        b = cshogi.Board(s)
        r = record_from_board(b)
        b2 = cshogi.Board(record_to_sfen(r))
        assert b2.sfen().split()[:3] == b.sfen().split()[:3]
