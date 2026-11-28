"""合法手生成を cshogi と照合する（設計案の「正しさのテスト」：合法手の照合・perft）。

既定では数千局面で手早く確かめる。設計案どおり 10 万局面で確かめるときは
    NNUE_FULL_TEST=1 python -m pytest tests/test_movegen_cshogi.py
"""

import os

import cshogi

from conftest import random_positions, run_engine_lines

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
