"""学習の通し確認（小さなデータ・CPU）：学習→途中から再開→最良のモデル→書き出し→エンジンで読む。"""

import csv
import json
import subprocess

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from nnue.export import main as export_main  # noqa: E402
from nnue.records import open_records, write_records  # noqa: E402
from nnue.train import changed_settings, main as train_main  # noqa: E402


@pytest.fixture(scope="module")
def data(engine_path, tmp_path_factory):
    d = tmp_path_factory.mktemp("data")
    subprocess.run([engine_path, "gensfen", "--out", str(d / "g.bin"), "--count", "3000", "--depth", "2",
                    "--threads", "2", "--seed", "5", "--hash", "4"], check=True, capture_output=True, timeout=300)
    r = open_records(d / "g.bin")
    write_records(d / "train.bin", r[:2600])
    write_records(d / "val.bin", r[2600:])
    return d


def test_train_resume_export(engine_path, data, tmp_path):
    out = tmp_path / "run"
    common = ["--train", str(data / "train.bin"), "--val", str(data / "val.bin"), "--out", str(out),
              "--batch-size", "512", "--device", "cpu"]
    assert train_main(common + ["--epochs", "1"]) == 0
    assert (out / "checkpoint.pt").exists() and (out / "best.pt").exists()
    # 同じコマンドで回数を増やすと、続きから 2 周目だけ行う
    assert train_main(common + ["--epochs", "2"]) == 0
    rows = list(csv.DictReader(open(out / "log.csv")))
    config = json.loads((out / "config.json").read_text(encoding="utf-8"))
    assert config["train_positions"] > 0 and config["args"]["batch_size"] == 512
    assert json.loads((out / "summary.json").read_text(encoding="utf-8"))["config"] == config
    assert [r["epoch"] for r in rows] == ["1", "2"]
    ck = torch.load(out / "checkpoint.pt", weights_only=False)
    assert ck["state"]["epoch"] == 2
    best = torch.load(out / "best.pt", weights_only=False)
    assert abs(best["val_loss"] - min(float(r["val_loss"]) for r in rows)) < 1e-5

    binf = tmp_path / "gen1.bin"
    assert export_main(["--model", str(out / "best.pt"), "--out", str(binf)]) == 0
    p = subprocess.run([engine_path, "evalsfen", str(binf)], input="startpos\n".replace("startpos", "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1"),
                       capture_output=True, text=True, check=True)
    assert abs(int(p.stdout.strip())) < 20000


def test_resume_refuses_different_settings(data, tmp_path, capsys):
    out = tmp_path / "run"
    common = ["--train", str(data / "train.bin"), "--val", str(data / "val.bin"), "--out", str(out),
              "--batch-size", "512", "--device", "cpu"]
    assert train_main(common + ["--epochs", "1"]) == 0
    before = (out / "checkpoint.pt").read_bytes()
    assert train_main(common + ["--epochs", "2", "--ft-lr-scale", "0.1"]) == 1
    assert "ft_lr_scale: 1.0 → 0.1" in capsys.readouterr().err
    assert (out / "checkpoint.pt").read_bytes() == before
    # 最初からやり直すなら、設定を変えてよい
    assert train_main(common + ["--epochs", "1", "--ft-lr-scale", "0.1", "--restart"]) == 0


def test_changed_settings_ignores_moved_folder():
    old = {"train": ["/content/work/data/v1/train.bin"], "val": "/content/work/data/v1/val.bin", "lam": 0.0}
    now = {"train": ["/tmp/v1/train.bin"], "val": "/tmp/v1/val.bin", "lam": 0.0, "skip_captures": False}
    assert changed_settings(old, now) == []
    # 前の版の途中状態には skip_captures がない（除かずに学習している）
    assert changed_settings(old, {**now, "skip_captures": True}) == ["skip_captures: False → True"]
    assert changed_settings(old, {**now, "train": ["/tmp/v2/train.bin"], "lam": 0.7}) == [
        "train: ['/content/work/data/v1/train.bin'] → ['/tmp/v2/train.bin']", "lam: 0.0 → 0.7"]


def test_stop_file_saves_and_exits(data, tmp_path):
    out = tmp_path / "run"
    out.mkdir()
    import threading
    import time

    def make_stop():
        time.sleep(1.5)
        (out / "STOP").write_text("")

    # 1 周がすぐ終わらないよう大きな周回数にして、途中で停止ファイルを置く
    t = threading.Thread(target=make_stop)
    common = ["--train", str(data / "train.bin"), "--val", str(data / "val.bin"), "--out", str(out),
              "--batch-size", "64", "--device", "cpu", "--epochs", "200"]
    # train は開始時に STOP を消すので、開始後に置く
    t.start()
    assert train_main(common) == 0
    t.join()
    ck = torch.load(out / "checkpoint.pt", weights_only=False)
    assert ck["state"]["epoch"] < 200
    assert not (out / "STOP").exists()
