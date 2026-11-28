"""整数化：Python の整数の計算とエンジンの評価値が 1 の位まで一致するか、小数との差が小さいか。"""

import subprocess

import cshogi
import numpy as np
import pytest

torch = pytest.importorskip("torch")

from conftest import random_positions  # noqa: E402
from nnue import constants as C  # noqa: E402
from nnue.dataset import to_torch  # noqa: E402
from nnue.export import eval_int, quantize, read_bin, write_bin  # noqa: E402
from nnue.model import NNUE  # noqa: E402
from nnue.records import record_from_board, record_to_sfen  # noqa: E402


@pytest.fixture(scope="module")
def net_and_recs(tmp_path_factory):
    torch.manual_seed(0)
    m = NNUE(factorize=True)
    with torch.no_grad():
        # 学習した後に近い大きさの重みにする（ゼロのままだと比べる意味がない）
        m.fp.weight.uniform_(-0.05, 0.05)
        m.ft.weight.uniform_(-0.05, 0.05)
    m.eval()
    sfens = random_positions(40, seed=17)
    recs = np.array([record_from_board(cshogi.Board(s)) for s in sfens])
    path = tmp_path_factory.mktemp("q") / "net.bin"
    write_bin(path, quantize(m), "test net")
    return m, recs, path


def test_engine_matches_numpy_exactly(engine_path, net_and_recs):
    m, recs, path = net_and_recs
    q, desc = read_bin(path)
    assert desc == "test net"
    iv = eval_int(q, recs)
    sfens = [record_to_sfen(r) for r in recs]
    p = subprocess.run([engine_path, "evalsfen", str(path)], input="\n".join(sfens) + "\n",
                       capture_output=True, text=True, check=True)
    ev = np.array([int(x) for x in p.stdout.split()])
    assert (ev == iv).all(), np.nonzero(ev != iv)


def test_float_and_int_are_close(net_and_recs):
    m, recs, path = net_and_recs
    q, _ = read_bin(path)
    with torch.no_grad():
        fv = m(to_torch(recs, "cpu")).numpy() * C.EVAL_SCALE
    iv = eval_int(q, recs)
    assert np.abs(fv - iv).mean() < 15
    assert np.corrcoef(fv, iv)[0, 1] > 0.99


def test_engine_rejects_wrong_file(engine_path, tmp_path, net_and_recs):
    _, _, path = net_and_recs
    data = bytearray(path.read_bytes())
    data[100] ^= 0xFF
    bad = tmp_path / "bad.bin"
    bad.write_bytes(bytes(data))
    p = subprocess.run([engine_path, "evalsfen", str(bad)], input="startpos\n", capture_output=True, text=True)
    assert p.returncode != 0 and "チェックサム" in p.stderr
    other = tmp_path / "other.bin"
    other.write_bytes(b"NOTANNUE" + bytes(100))
    p = subprocess.run([engine_path, "evalsfen", str(other)], input="", capture_output=True, text=True)
    assert p.returncode != 0 and "先頭の印" in p.stderr
