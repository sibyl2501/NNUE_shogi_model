"""教師データ生成モード：書いた局面が正しいこと、止めても続きから同じ結果になること。"""

import json
import subprocess

import cshogi
import numpy as np

from nnue.records import FLAG_HAS_SCORE, FLAG_IN_CHECK, decode_move_usi, open_records, record_to_sfen


def gensfen(engine_path, out, count, threads=1, seed=3):
    subprocess.run([engine_path, "gensfen", "--out", str(out), "--count", str(count), "--depth", "2",
                    "--threads", str(threads), "--seed", str(seed), "--random-moves", "6", "--hash", "4"],
                   check=True, capture_output=True, text=True, timeout=300)


def test_records_are_valid(engine_path, tmp_path):
    out = tmp_path / "g.bin"
    gensfen(engine_path, out, 600, threads=2)
    r = open_records(out)
    assert len(r) == 600
    assert ((r["flags"] & FLAG_HAS_SCORE) != 0).all()
    assert ((r["flags"] & FLAG_IN_CHECK) == 0).all()
    assert set(np.unique(r["result"])) <= {-1, 0, 1}
    for rec in r[::25]:
        b = cshogi.Board(record_to_sfen(rec))
        assert b.is_ok()
        assert b.is_legal(b.move_from_usi(decode_move_usi(rec["move"])))
    prog = json.loads((tmp_path / "g.bin.progress.json").read_text())
    assert prog["records"] == 600


def test_resume_continues_same_data(engine_path, tmp_path):
    a = tmp_path / "a.bin"
    gensfen(engine_path, a, 300)
    first = a.read_bytes()
    gensfen(engine_path, a, 700)  # 続きから
    data = a.read_bytes()
    # 前に作った分はそのまま残り、ちょうど 700 局面になる
    # （上限で切った最後の対局の続きは作らず、次の対局番号から始める）
    assert data[:len(first)] == first
    assert len(data) == 700 * 104


def test_same_seed_same_data(engine_path, tmp_path):
    # 1 スレッドなら、対局番号ごとに乱数の種と置換表が決まるので、何回作っても同じ内容になる
    a, b = tmp_path / "a.bin", tmp_path / "b.bin"
    gensfen(engine_path, a, 400)
    gensfen(engine_path, b, 400)
    assert a.read_bytes() == b.read_bytes()


def test_refuses_existing_file_without_progress(engine_path, tmp_path):
    out = tmp_path / "x.bin"
    out.write_bytes(b"\0" * 104)
    p = subprocess.run([engine_path, "gensfen", "--out", str(out), "--count", "10"], capture_output=True, text=True)
    assert p.returncode != 0 and "進み具合" in p.stderr
