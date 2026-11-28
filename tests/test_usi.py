"""USI のやり取り・時間を守るか・壊れた入力で落ちないか。

時間のテストは既定で 15 手。設計案どおり 1,000 手で測るときは NNUE_FULL_TEST=1。
"""

import os
import random
import subprocess
import time

import cshogi

from nnue.usi_client import UsiEngine

FULL = os.environ.get("NNUE_FULL_TEST") == "1"


def test_handshake_and_options(engine_path):
    with UsiEngine(engine_path, {"USI_Hash": 16, "MultiPV": 3}) as e:
        assert e.name == "ShogiNNUE"
        r = e.go("startpos", depth=4)
        assert len(r.multipv) == 3
        b = cshogi.Board()
        assert b.is_legal(b.move_from_usi(r.bestmove))


def test_respects_byoyomi(engine_path):
    n = 1000 if FULL else 15
    worst = 0.0
    with UsiEngine(engine_path, {"USI_Hash": 64}) as e:
        b = cshogi.Board()
        moves = []
        for _ in range(n):
            if b.is_game_over():
                b = cshogi.Board()
                moves = []
                e.new_game()
            pos = "startpos" + (" moves " + " ".join(moves) if moves else "")
            r = e.go(pos, byoyomi=1000)
            worst = max(worst, r.elapsed_ms)
            m = b.move_from_usi(r.bestmove)
            b.push(m)
            moves.append(r.bestmove)
    # 指定した思考時間 ＋ 50 ミリ秒以内（N-03）
    assert worst <= 1050, worst


def test_node_limit_is_deterministic(engine_path):
    res = []
    for _ in range(2):
        with UsiEngine(engine_path, {"USI_Hash": 16}) as e:
            r = e.go("startpos moves 7g7f 3c3d", nodes=30000)
            res.append((r.bestmove, r.nodes, r.score_cp))
    assert res[0] == res[1]


def test_survives_garbage_input(engine_path):
    rng = random.Random(1)
    junk = ["position", "position sfen", "position sfen x y z", "position startpos moves 7g7f 7g7f",
            "go nodes -5", "go depth abc", "setoption", "setoption name", "setoption name USI_Hash value -1",
            "position sfen 9/9/9/9/9/9/9/9/9 b - 1", "position sfen lnsgkgsnl/9/9/9/9/9/9/9/9 b - 1",
            "\x00\x01\x02", "isready isready", "stop", "ponderhit", "go mate 5", "perft 2", "d", "eval", "moves"]
    for _ in range(200):
        k = rng.randint(1, 30)
        junk.append("".join(rng.choice("abcdefghi123456789+*/ PLNSGBRKplnsgbrk") for _ in range(k)))
    script = "\n".join(junk) + "\nisready\nposition startpos\ngo depth 3\nquit\n"
    p = subprocess.run([engine_path], input=script, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0
    assert "readyok" in p.stdout and "bestmove" in p.stdout
    assert "panicked" not in p.stderr


def test_stop_and_infinite(engine_path):
    e = UsiEngine(engine_path, {"USI_Hash": 16})
    try:
        e.send("position startpos")
        t0 = time.monotonic()
        e.send("go infinite")
        time.sleep(0.5)
        e.stop()
        got = None
        for line in e._until("bestmove", 5):
            got = line
        assert got.startswith("bestmove")
        assert time.monotonic() - t0 < 3
    finally:
        e.quit()


def test_bad_eval_file_falls_back_to_material(engine_path, tmp_path):
    bad = tmp_path / "broken.bin"
    bad.write_bytes(b"garbage")
    with UsiEngine(engine_path, {"EvalFile": str(bad)}) as e:
        assert any("could not be loaded" in ln for ln in e.log)
        r = e.go("startpos", depth=3)
        assert r.bestmove
