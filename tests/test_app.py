"""デスクトップアプリ：画面を出さずに（offscreen）動かして確かめる。

PySide6 がなければ飛ばす。Mac での見た目は手で確かめる。
"""

import os
import shutil
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
torch = pytest.importorskip("torch")

import cshogi  # noqa: E402
from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait_until(cond, timeout=20):
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        wait(50)
    return cond()


@pytest.fixture()
def home(tmp_path, monkeypatch, engine_path):
    """アプリのフォルダを一時フォルダに作る（本物の models/ や settings.json を汚さない）。"""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    h = tmp_path / "app"
    (h / "engine" / "target" / "release").mkdir(parents=True)
    shutil.copy2(engine_path, h / "engine" / "target" / "release" / "shogi-nnue-engine")
    shutil.copytree(root / "src", h / "src", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(root / "notebooks", h / "notebooks")
    shutil.copy2(root / "pyproject.toml", h / "pyproject.toml")
    import importlib
    import shogi_app.settings as P
    monkeypatch.setattr(P, "APP_DIR", h)
    monkeypatch.setattr(P, "ENGINE_DIR", h / "engine")
    monkeypatch.setattr(P, "ENGINE", h / "engine" / "target" / "release" / "shogi-nnue-engine")
    monkeypatch.setattr(P, "MODELS_DIR", h / "models" / "nnue")
    monkeypatch.setattr(P, "DATA_DIR", h / "data" / "nnue")
    monkeypatch.setattr(P, "KIFU_DIR", h / "kifu")
    monkeypatch.setattr(P, "SETTINGS_FILE", h / "settings.json")
    monkeypatch.setattr(P, "LOG_DIR", h / "logs")
    monkeypatch.setattr(P, "SRC_DIR", h / "src")
    # 各モジュールが from .settings import で持っている名前も差し替える
    import shogi_app.analysis_tab, shogi_app.engine_session, shogi_app.main_window, shogi_app.models, \
        shogi_app.play_tab, shogi_app.settings, shogi_app.train_tab  # noqa: E401
    for mod in (shogi_app.analysis_tab, shogi_app.engine_session, shogi_app.main_window, shogi_app.models,
                shogi_app.play_tab, shogi_app.settings, shogi_app.train_tab):
        for name in ("APP_DIR", "ENGINE_DIR", "ENGINE", "MODELS_DIR", "DATA_DIR", "KIFU_DIR", "SETTINGS_FILE", "SRC_DIR"):
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, getattr(P, name))
    importlib.invalidate_caches()
    return h


def make_model(path, desc="テスト用モデル"):
    from nnue.export import quantize, write_bin
    from nnue.model import NNUE
    torch.manual_seed(0)
    write_bin(path, quantize(NNUE()), desc)


def test_play_and_analysis(app, home):
    from shogi_app.main_window import MainWindow
    w = MainWindow()
    w.show()
    p = w.play
    p.new_game()
    assert p.view.interactive
    p.on_human_move(p.board.move_from_usi("7g7f"))
    assert wait_until(lambda: len(p.moves) == 2 and p.req is None)
    assert p.board.turn == 0 and not p.over
    # 待った：自分の番（初手の前）に戻る
    p.undo()
    assert len(p.moves) == 0 and p.board.turn == 0
    # 棋譜解析：短い棋譜を解析して、すべての局面に評価値が入る
    a = w.analysis
    a.set_game(cshogi.Board().sfen(), ["7g7f", "3c3d", "8h2b+", "3a2b"], "テスト")
    a.cb_time.setCurrentIndex(0)
    a.start()
    assert wait_until(lambda: not a.running, 30)
    assert all(v is not None for v in a.engine_vals)
    assert a.material_vals[3] > 0  # 角を取った直後は先手が駒得
    w.close()


def test_save_kifu_roundtrip(app, home):
    from shogi_app.main_window import MainWindow
    w = MainWindow()
    p = w.play
    p.new_game()
    p.on_human_move(p.board.move_from_usi("2g2f"))
    assert wait_until(lambda: p.req is None and len(p.moves) == 2)
    path = p.save_kifu()
    from nnue.convert import parse_kifu_file
    games = parse_kifu_file(str(path))
    assert [cshogi.move_to_usi(m) for m in games[0][2]] == [cshogi.move_to_usi(m) for m in p.moves]
    w.close()


def test_drive_roundtrip(app, home, tmp_path):
    """① コードの書き出し → ③ Colab が置いたモデルの取り込み（壊れたものは断る）→ 選んで対局に使う。"""
    from shogi_app import models as M
    from shogi_app.main_window import MainWindow
    drive = tmp_path / "GoogleDrive" / "マイドライブ" / "shogi_nnue"
    drive.mkdir(parents=True)
    code = M.export_code_to_drive(drive)
    assert (code / "src" / "nnue" / "train.py").exists()
    assert (drive / "train_nnue_colab.ipynb").exists()
    # Colab が書き出したつもりのモデル
    (drive / "models").mkdir()
    make_model(drive / "models" / "gen1.bin", "data=floodgate_v1 epoch=3")
    (drive / "models" / "broken.bin").write_bytes(b"SHOGINNU" + b"\0" * 100)
    added, skipped = M.import_new_models(drive)
    assert added == ["gen1.bin"]
    assert skipped and skipped[0][0] == "broken.bin"
    # もう一度やっても同じものは取り込まない
    assert M.import_new_models(drive)[0] == []

    w = MainWindow()
    w.show()
    names = [w.cb_model.itemData(i) for i in range(w.cb_model.count())]
    assert any(str(n).endswith("gen1.bin") for n in names)
    w.select_model([n for n in names if str(n).endswith("gen1.bin")][0])
    p = w.play
    p.new_game()
    p.on_human_move(p.board.move_from_usi("7g7f"))
    assert wait_until(lambda: p.req is None and len(p.moves) == 2)
    assert "gen1" in (w.statusBar().currentMessage() + " ".join(w.play_engine.warnings)) or not w.play_engine.warnings
    w.close()


def test_gensfen_from_app(app, home):
    from shogi_app.main_window import MainWindow
    w = MainWindow()
    g = w.train.gensfen
    g.ed_name.setText("t1")
    g.sp_count.setValue(1000)
    g.sp_depth.setValue(2)
    g.sp_threads.setValue(2)
    g.start()
    assert wait_until(lambda: g.proc is None, 60)
    from shogi_app.settings import DATA_DIR
    import shogi_app.settings as P
    assert (P.DATA_DIR / "t1" / "g.bin").stat().st_size == 1000 * 104
    assert g.progress.value() == 1000
    _ = DATA_DIR
    w.close()
