"""特殊ルール（千日手・連続王手の千日手・入玉宣言・打ち歩詰め）をエンジンと cshogi で確かめる。"""

import cshogi

from nnue.usi_client import UsiEngine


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
