"""USI のやり取り・時間を守るか・壊れた入力で落ちないか・特殊ルール（千日手・入玉宣言・打ち歩詰め）。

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


def test_uses_all_of_byoyomi(engine_path):
    # 使わなければ消える時間（秒読み・movetime）は、最後まで読みに使う。秒読みは通信の余裕 100 ミリ秒を引く
    positions = ["startpos", "sfen ln1g3nl/1r1sk1gb1/p1ppppspp/1p4p2/7P1/2P6/PPSPPPP1P/1B3S1R1/LN1GKG1NL b - 15",
                 "sfen lnsg1g1nl/1r3k1b1/pppp1pppp/4s4/9/2P1P4/PP1P1PPPP/1BK2S1R1/LNSG1G1NL b - 9"]
    with UsiEngine(engine_path, {"USI_Hash": 16}) as e:
        for pos in positions:
            for kw, usable in (({"byoyomi": 500}, 400), ({"movetime": 400}, 400)):
                e.new_game()
                r = e.go(pos, **kw)
                assert usable - 10 <= r.elapsed_ms <= usable + 150, (pos, kw, r.elapsed_ms)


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


# ---- 特殊ルール（千日手・連続王手の千日手・入玉宣言・打ち歩詰め）をエンジンと cshogi で確かめる ----
def go(engine_path, position, **kw):
    with UsiEngine(engine_path, {"USI_Hash": 16}) as e:
        return e.go(position, **kw)


def test_pawn_drop_mate_not_played(engine_path):
    # 1二に歩を打てば詰むが打ち歩詰め。エンジンはその手を指さない（cshogi も合法手に入れない）
    sfen = "7nk/9/7G1/9/9/9/9/9/K8 b P 1"
    b = cshogi.Board(sfen)
    assert "P*1b" not in [cshogi.move_to_usi(m) for m in b.legal_moves]
    r = go(engine_path, f"sfen {sfen}", depth=4)
    assert r.bestmove != "P*1b"


def test_declares_nyugyoku_win(engine_path):
    sfen = "K+R+BGGSS2/LLPPPP3/NN7/9/9/9/9/9/4k4 b RBP 1"
    assert cshogi.Board(sfen).is_nyugyoku()
    r = go(engine_path, f"sfen {sfen}", depth=3)
    assert r.bestmove == "win"


def test_resigns_when_mated(engine_path):
    r = go(engine_path, "sfen 7Gk/7G1/9/9/9/9/9/9/K8 w - 1", depth=3)
    assert r.bestmove == "resign"


def test_finds_mate_in_one(engine_path):
    r = go(engine_path, "sfen 7nk/9/7G1/9/9/9/9/9/K8 b G 1", depth=2)
    assert r.bestmove == "G*1b" and r.mate == 1


def test_perpetual_check_is_avoided(engine_path):
    # 先手の飛車が 4九⇔5九 と動いて王手をくり返し、後手玉が 5一⇔4一 と逃げる。
    # 2 周した後、もう一度 5九 に王手すると「連続王手の千日手」の流れになり先手の反則負けなので、指さない。
    start = "4k4/9/9/9/9/9/9/9/K4R3 b - 1"
    b = cshogi.Board(start)
    cycle = ["4i5i", "5a4a", "5i4i", "4a5a"]
    moves = []
    for _ in range(2):
        for u in cycle:
            m = b.move_from_usi(u)
            assert b.is_legal(m), u
            b.push(m)
            moves.append(u)
    r = go(engine_path, f"sfen {start} moves " + " ".join(moves), depth=6)
    assert r.bestmove != "4i5i"
    assert b.is_legal(b.move_from_usi(r.bestmove))


def test_repetition_draw_is_recognized(engine_path):
    # 王手のない千日手は引き分け（0）。玉どうしが行ったり来たりするだけの局面では、評価値 0 の読みになる
    start = "4k4/9/9/9/9/9/9/9/4K4 b - 1"
    r = go(engine_path, f"sfen {start}", depth=8)
    assert r.score_cp == 0
