"""テストの共通の準備：エンジンをビルドし、ランダムな局面を作る道具を用意する。"""

import pathlib
import random
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
ENGINE = ROOT / "engine" / "target" / "release" / ("shogi-nnue-engine.exe" if sys.platform == "win32" else "shogi-nnue-engine")


@pytest.fixture(scope="session")
def engine_path():
    # ビルド済みなら一瞬で終わる。テストは常に今のソースのエンジンで行う
    subprocess.run(["cargo", "build", "--release", "--quiet"], cwd=ROOT / "engine", check=True)
    return str(ENGINE)


def random_positions(n_games, seed, max_plies=200, capture_bias=0.5):
    """cshogi でランダムに指し進めた局面（SFEN）の一覧。持ち駒の多い局面も出るように駒取りをやや優先。"""
    import cshogi
    rng = random.Random(seed)
    out = []
    for _ in range(n_games):
        b = cshogi.Board()
        for _ in range(rng.randint(0, max_plies)):
            ms = list(b.legal_moves)
            if not ms:
                break
            caps = [m for m in ms if cshogi.move_is_drop(m) or b.piece(cshogi.move_to(m)) != 0]
            b.push(rng.choice(caps if caps and rng.random() < capture_bias else ms))
            out.append(b.sfen())
    return out


def run_engine_lines(engine_path, sub_args, lines, timeout=600):
    p = subprocess.run([engine_path] + sub_args, input="\n".join(lines) + "\n", capture_output=True, text=True, timeout=timeout)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip().split("\n")
