"""アプリ（Swift）の将棋の処理を cshogi と照合する。Mac で swiftc があるときだけ動く。"""

import pathlib
import random
import shutil
import subprocess
import sys

import cshogi
import numpy as np
import pytest
from cshogi import CSA

from nnue.convert import parse_kifu_file
from nnue.dataset import material_eval
from nnue.records import record_from_board

ROOT = pathlib.Path(__file__).resolve().parents[1]
START = cshogi.Board().sfen()
pytestmark = pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc"), reason="swiftc がない")


@pytest.fixture(scope="module")
def check(tmp_path_factory, engine_path):
    d = tmp_path_factory.mktemp("native")
    shutil.copy2(engine_path, d)  # 合法手はエンジンに聞くので、同じ場所に置く
    subprocess.run(["swiftc", "-O", "-swift-version", "5", "-parse-as-library", str(ROOT / "native" / "Shogi.swift"),
                    str(ROOT / "native" / "Engine.swift"), str(ROOT / "tests" / "native" / "check.swift"), "-o", str(d / "check")], check=True)

    def run(*args, lines=()):
        p = subprocess.run([str(d / "check"), *map(str, args)], input="".join(x + "\n" for x in lines), capture_output=True, text=True, timeout=120)
        assert p.returncode == 0, p.stderr
        return p.stdout.splitlines()
    return run


@pytest.fixture(scope="module")
def games():
    """ランダムな対局。駒打ちと成る手を多めにする。"""
    rng, out = random.Random(5), []
    for _ in range(60):
        b, moves = cshogi.Board(), []
        for _ in range(rng.randint(20, 220)):
            ms = list(b.legal_moves)
            if not ms:
                break
            special = [m for m in ms if cshogi.move_is_promotion(m) or cshogi.move_is_drop(m)]
            m = rng.choice(special if special and rng.random() < 0.35 else ms)
            b.push(m)
            moves.append(cshogi.move_to_usi(m))
        out.append(moves)
    return out


def test_board_matches_cshogi(check, games):
    rows = iter(check("replay", lines=[f"{START}|{' '.join(g)}" for g in games]))
    recs, material = [], []
    for g in games:
        b = cshogi.Board()
        for u in g:
            b.push_usi(u)
            sfen, v, _ = next(rows).split("\t")
            assert sfen == b.sfen()
            recs.append(record_from_board(b))
            material.append(int(v) if b.turn == 0 else -int(v))
    assert (material_eval(np.array(recs)) == np.array(material)).all()


def test_kifu_roundtrip(check, games, tmp_path):
    # アプリが書いた KIF を、cshogi とアプリの両方で読む
    check("kif", tmp_path, lines=[" ".join(g) for g in games])
    paths = [tmp_path / f"{i}.kif" for i in range(len(games))]
    for i, g in enumerate(games):
        (_, _, moves, win, _), = parse_kifu_file(str(paths[i]))
        assert [cshogi.move_to_usi(m) for m in moves] == g and win == i % 2 + 1
    # cshogi が書いた CSA も読む
    for i, g in enumerate(games[:20]):
        p, b = tmp_path / f"{i}.csa", cshogi.Board()
        e = CSA.Exporter(str(p))
        e.info(cshogi.Board(), names=["先", "後"])
        for u in g:
            m = b.move_from_usi(u)
            e.move(m)
            b.push(m)
        e.endgame("%TORYO")
        e.close()
        paths.append(p)
    for row, g in zip(check("read", *paths), games + games[:20]):
        f = row.split("\t")
        assert f[1] == "true" and f[6] == " ".join(g), row[:200]


def test_endings(check):
    shuffle = "5i5h 5a5b 5h5i 5b5a "
    perpetual = "1i1a 5a5b " + "1a1b 5b5a 1b1a 5a5b " * 2 + "1a1b 5b5a 1b1a"
    assert check("end", lines=[
        f"{START}|{shuffle * 3}", f"{START}|{shuffle * 2}",
        "8k/9/8G/9/9/9/9/9/K7R b G 1|G*1b",
        f"4k4/9/9/9/9/9/9/9/4K3R b - 1|{perpetual}",
    ]) == ["12 引き分け 千日手", "8 -", "1 先手 詰み", "13 後手 連続王手の千日手"]
