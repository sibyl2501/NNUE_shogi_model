"""メイン画面：上に「評価関数（モデル）」の選択欄、その下に 対局・棋譜解析・学習 のタブ。"""

import sys
from pathlib import Path

from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QLabel, QMainWindow, QMessageBox,
                               QPlainTextEdit, QPushButton, QTabWidget, QToolBar, QVBoxLayout, QWidget)

from . import models as M
from . import settings as S
from .analysis_tab import AnalysisTab
from .engine_session import EngineSession
from .macos_fix import unhide_qt_plugins
from .settings import APP_DIR, ENGINE, ENGINE_DIR, MODELS_DIR, ensure_dirs
from .play_tab import PlayTab
from .train_tab import TrainTab


class BuildDialog(QDialog):
    """エンジン（Rust）をビルドする。cargo が入っていれば、このアプリから実行できる。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("エンジンのビルド")
        self.resize(640, 400)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.bt = QPushButton("ビルドを始める")
        self.bt.clicked.connect(self.build)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"エンジン（{ENGINE}）がまだありません。\n"
                             "Rust（cargo）が入っていれば、ここでビルドできます。入っていなければ Setup.command を実行してください。"))
        lay.addWidget(self.log, 1)
        lay.addWidget(self.bt)
        self.proc = None

    def build(self):
        cargo = None
        for c in (Path.home() / ".cargo" / "bin" / "cargo", Path("/opt/homebrew/bin/cargo"), Path("/usr/local/bin/cargo")):
            if c.exists():
                cargo = str(c)
                break
        if cargo is None:
            self.log.appendPlainText("cargo が見つかりません。Setup.command を実行してください。")
            return
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(str(ENGINE_DIR))
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(
            lambda: self.log.appendPlainText(bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace").rstrip()))
        self.proc.finished.connect(lambda code, _s: self.log.appendPlainText(
            "できました。このウィンドウを閉じてください。" if code == 0 and ENGINE.exists() else f"失敗しました（{code}）"))
        self.proc.start(cargo, ["build", "--release"])
        self.bt.setEnabled(False)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        ensure_dirs()
        self.settings = S.load()
        self.setWindowTitle("NNUE 将棋エンジン")
        self.resize(1280, 860)

        # 対局と解析は別々のエンジン（同時に使えるように）。解析の方は置換表を小さく
        self.play_engine = EngineSession(hash_mb=int(self.settings.get("hash_mb", 256)))
        self.analysis_engine = EngineSession(hash_mb=64)

        tb = QToolBar("評価関数")
        tb.setMovable(False)
        self.addToolBar(tb)
        tb.addWidget(QLabel(" 評価関数（モデル）： "))
        self.cb_model = QComboBox()
        self.cb_model.setMinimumWidth(360)
        self.cb_model.currentIndexChanged.connect(self.on_model_changed)
        tb.addWidget(self.cb_model)
        self.lb_engine = QLabel("")
        tb.addWidget(self.lb_engine)

        self.play = PlayTab(self.settings, self.play_engine)
        self.analysis = AnalysisTab(self.settings, self.analysis_engine)
        self.train = TrainTab(self.settings, self.current_model)
        self.play.send_to_analysis.connect(self.on_send_to_analysis)
        self.train.models.models_changed.connect(self.reload_models)
        self.train.models.use_model.connect(self.select_model)
        self.train.colab.imported.connect(self.on_imported)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.play, "対局")
        self.tabs.addTab(self.analysis, "棋譜解析")
        self.tabs.addTab(self.train, "学習・教師データ作り")
        self.setCentralWidget(self.tabs)
        for e in (self.play_engine, self.analysis_engine):
            e.status.connect(self.statusBar().showMessage)
        self.statusBar().showMessage(f"アプリのフォルダ：{APP_DIR}")

        self.reload_models()
        if not ENGINE.exists():
            self.lb_engine.setText("　⚠ エンジンがまだビルドされていません")

    # ---- モデルの選択 ----
    def current_model(self):
        return self.cb_model.currentData() or ""

    def reload_models(self):
        want = self.settings.get("eval_file", "")
        self.cb_model.blockSignals(True)
        self.cb_model.clear()
        self.cb_model.addItem("駒の点数（評価関数なし）", "")
        for info in M.list_models():
            if info["ok"]:
                self.cb_model.addItem(f"{info['name']}　— {info['description'][:60]}", str(info["path"]))
                self.cb_model.setItemData(self.cb_model.count() - 1, info["description"], Qt.ToolTipRole)
        i = self.cb_model.findData(want)
        self.cb_model.setCurrentIndex(i if i >= 0 else 0)
        self.cb_model.blockSignals(False)
        self.on_model_changed()

    def select_model(self, path):
        i = self.cb_model.findData(path)
        if i >= 0:
            self.cb_model.setCurrentIndex(i)
            self.statusBar().showMessage(f"評価関数を {Path(path).name} にしました（次に考えるときから使います）")

    def on_model_changed(self):
        m = self.current_model()
        for e in (self.play_engine, self.analysis_engine):
            e.set_eval_file(m)
        self.settings["eval_file"] = m
        S.save(self.settings)
        self.train.gensfen.refresh_model()

    def on_imported(self, names):
        self.reload_models()
        QMessageBox.information(self, "新しいモデル", "ドライブから取り込みました：\n" + "\n".join(names)
                                + "\n\n上の「評価関数」の欄で選ぶと使えます。")

    def on_send_to_analysis(self, sfen, moves, title):
        self.analysis.set_game(sfen, moves, title)
        self.tabs.setCurrentWidget(self.analysis)

    def showEvent(self, ev):
        super().showEvent(ev)
        if not ENGINE.exists() and not getattr(self, "_asked_build", False):
            self._asked_build = True
            BuildDialog(self).exec()
            self.lb_engine.setText("" if ENGINE.exists() else "　⚠ エンジンがまだビルドされていません")

    def closeEvent(self, ev):
        self.train.gensfen.shutdown()
        for e in (self.play_engine, self.analysis_engine):
            e.close()
        super().closeEvent(ev)


def main(argv=None):
    unhide_qt_plugins()  # Qt の部品が「隠し」扱いだと起動できない（macos_fix.py）
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("NNUE 将棋エンジン")
    w = MainWindow()
    w.show()
    return app.exec()
