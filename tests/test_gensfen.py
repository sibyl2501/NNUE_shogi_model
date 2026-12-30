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


def test_resume_refuses_different_settings(engine_path, tmp_path):
    # 設定の違う局面が 1 つのファイルに混ざらないように断り、データにも進み具合にも手を付けない
    out, prog = tmp_path / "g.bin", tmp_path / "g.bin.progress.json"
    net, moved = tmp_path / "n1.bin", tmp_path / "moved.bin"
    subprocess.run([engine_path, "randomnet", str(net), "1"], check=True)
    subprocess.run([engine_path, "randomnet", str(tmp_path / "n2.bin"), "2"], check=True)
    base = {"--depth": "1", "--seed": "3", "--random-moves": "6", "--hash": "4", "--eval": str(net)}

    def run(count, **kw):
        opts = {**base, **{"--" + k: v for k, v in kw.items()}}
        args = [x for kv in opts.items() for x in kv]
        return subprocess.run([engine_path, "gensfen", "--out", str(out), "--count", str(count)] + args,
                              capture_output=True, text=True, timeout=300)

    assert run(100).returncode == 0
    before = out.read_bytes(), prog.read_bytes()
    for kw in ({"depth": "2"}, {"seed": "4"}, {"eval": str(tmp_path / "n2.bin")}):
        p = run(200, **kw)
        assert p.returncode != 0 and "設定が違う" in p.stderr, kw
        assert (out.read_bytes(), prog.read_bytes()) == before
    # 評価関数の置き場所とスレッド数が変わっただけなら再開できる
    net.rename(moved)
    assert run(200, eval=str(moved), threads="2").returncode == 0
    assert out.stat().st_size == 200 * 104


def test_resume_reads_old_progress_file(engine_path, tmp_path):
    # チェックサムなどの項目がない、前の版の進み具合ファイルからも再開できる
    out, prog = tmp_path / "g.bin", tmp_path / "g.bin.progress.json"
    gensfen(engine_path, out, 100)
    d = json.loads(prog.read_text())
    for k in ("eval_crc", "book_crc", "hash_mb", "max_ply"):
        del d[k]
    prog.write_text(json.dumps(d, indent=2))
    gensfen(engine_path, out, 200)
    assert len(open_records(out)) == 200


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
