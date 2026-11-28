"""Python の特徴量の計算が、エンジン（Rust）と完全に同じ番号を出すか。"""

import cshogi
import numpy as np

from conftest import random_positions, run_engine_lines
from nnue import constants as C
from nnue.features import halfkp_batch, perspective_features
from nnue.records import record_from_board, record_to_sfen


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
