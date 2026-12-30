"""学習・教師データ作りタブ。

学習そのもの（GPU を使う）は Google Colab で行い、Mac とは Google ドライブでファイルを受け渡す。
動くのは「パラメーターだけのモデル」（評価関数ファイル .bin）と、学習のコード・データだけ。

    Mac（このアプリ）                    Google ドライブ / shogi_nnue/           Colab
    ① 学習コードを書き出す  ──────→  code/                  ──→  ノートブックが読み込む
    ② 教師データを送る      ──────→  data/<名前>/           ──→  学習に使う
    ③ モデルを取り込む      ←──────  models/<名前>.bin      ←──  学習して書き出す
"""

import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget)

from . import models as M
from . import settings as S
from .settings import APP_DIR, DATA_DIR, ENGINE, MODELS_DIR, SRC_DIR


def open_folder(path):
    Path(path).mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class LogBox(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setMaximumBlockCount(2000)

    def log(self, text):
        self.appendPlainText(text.rstrip())


class ModelsPage(QWidget):
    """モデル（評価関数ファイル）の一覧と追加。"""
    models_changed = Signal()
    use_model = Signal(str)

    def __init__(self):
        super().__init__()
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["名前", "説明（学習データ・何周目・確認用の誤差）", "大きさ", "状態"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        bt_add = QPushButton("ファイルから追加…")
        bt_open = QPushButton("フォルダを開く")
        bt_use = QPushButton("選んだモデルを使う")
        bt_reload = QPushButton("一覧を更新")
        bt_add.clicked.connect(self.add_file)
        bt_open.clicked.connect(lambda: open_folder(MODELS_DIR))
        bt_use.clicked.connect(self.use_selected)
        bt_reload.clicked.connect(self.reload)
        bl = QHBoxLayout()
        for b in (bt_add, bt_open, bt_reload):
            bl.addWidget(b)
        bl.addStretch(1)
        bl.addWidget(bt_use)
        note = QLabel(f"モデルの置き場所：{MODELS_DIR}\n"
                      "モデル＝学習したパラメーターだけのファイル（約64MB）。画面上の「評価関数」で選ぶと、対局・解析に使われます。")
        note.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addWidget(note)
        lay.addWidget(self.table, 1)
        lay.addLayout(bl)
        self.infos = []
        self.reload()

    def reload(self):
        self.infos = M.list_models()
        self.table.setRowCount(len(self.infos))
        for r, info in enumerate(self.infos):
            vals = [info["name"], info["description"], f"{info['size'] / 1e6:.1f} MB",
                    "使える" if info["ok"] else "使えない：" + info["reason"]]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setToolTip(v)
                self.table.setItem(r, c, it)
        self.models_changed.emit()

    def add_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "評価関数ファイルを選ぶ", str(Path.home()), "評価関数 (*.bin)")
        if not path:
            return
        ok, msg = M.add_model_file(path)
        if ok:
            QMessageBox.information(self, "追加しました", f"{msg} を追加しました")
            self.reload()
        else:
            QMessageBox.warning(self, "追加できません", msg)

    def use_selected(self):
        r = self.table.currentRow()
        if 0 <= r < len(self.infos):
            if not self.infos[r]["ok"]:
                QMessageBox.warning(self, "使えません", self.infos[r]["reason"])
                return
            self.use_model.emit(str(self.infos[r]["path"]))


class ColabPage(QWidget):
    """Google ドライブ経由で Colab とファイルを受け渡す。"""
    imported = Signal(list)

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        steps = QLabel(
            "<b>Colab で学習する手順</b><br>"
            "1. Mac に「パソコン版 Google ドライブ」を入れておく（ドライブのフォルダが Finder に出ます）<br>"
            "2. 下の ① を押して、学習のコードをドライブに書き出す（初回と、コードを更新したとき）<br>"
            "3. 段階3なら ② で教師データを送る（段階2は Colab で floodgate の棋譜を取得するので不要）<br>"
            "4. ドライブの <code>shogi_nnue/train_nnue_colab.ipynb</code> を Colab で開いて、上から順に実行<br>"
            "5. 学習が終わると <code>shogi_nnue/models/</code> にモデルができるので、③ で取り込む")
        steps.setWordWrap(True)
        steps.setTextFormat(Qt.RichText)

        self.ed_drive = QLineEdit(settings.get("drive_dir") or str(M.detect_drive_dir() or ""))
        self.ed_drive.setPlaceholderText("例：~/Library/CloudStorage/GoogleDrive-…/マイドライブ/shogi_nnue")
        bt_browse = QPushButton("選ぶ…")
        bt_detect = QPushButton("自動で探す")
        bt_browse.clicked.connect(self.browse)
        bt_detect.clicked.connect(self.detect)
        dl = QHBoxLayout()
        dl.addWidget(QLabel("ドライブの shogi_nnue フォルダ"))
        dl.addWidget(self.ed_drive, 1)
        dl.addWidget(bt_browse)
        dl.addWidget(bt_detect)

        self.bt_code = QPushButton("① 学習コードをドライブに書き出す")
        self.cb_data = QComboBox()
        self.bt_data = QPushButton("② この教師データをドライブに送る")
        self.bt_import = QPushButton("③ ドライブの新しいモデルを取り込む")
        self.ck_auto = QCheckBox("1分ごとに自動で取り込む")
        self.ck_auto.setChecked(bool(settings.get("auto_import", True)))
        self.bt_code.clicked.connect(self.export_code)
        self.bt_data.clicked.connect(self.export_data)
        self.bt_import.clicked.connect(lambda: self.import_models(quiet=False))
        self.ck_auto.toggled.connect(self.save_settings)
        bt_open_drive = QPushButton("ドライブのフォルダを開く")
        bt_open_drive.clicked.connect(lambda: self.drive_dir() and open_folder(self.drive_dir()))

        row2 = QHBoxLayout()
        row2.addWidget(self.cb_data, 1)
        row2.addWidget(self.bt_data)
        row3 = QHBoxLayout()
        row3.addWidget(self.bt_import)
        row3.addWidget(self.ck_auto)
        row3.addStretch(1)
        row3.addWidget(bt_open_drive)

        self.logbox = LogBox()
        lay = QVBoxLayout(self)
        lay.addWidget(steps)
        lay.addLayout(dl)
        lay.addWidget(self.bt_code)
        lay.addLayout(row2)
        lay.addLayout(row3)
        lay.addWidget(self.logbox, 1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.ck_auto.isChecked() and self.import_models(quiet=True))
        self.timer.start(60_000)
        self.refresh_data_list()

    def drive_dir(self):
        t = self.ed_drive.text().strip()
        return Path(os.path.expanduser(t)) if t else None

    def save_settings(self):
        self.settings["drive_dir"] = self.ed_drive.text().strip()
        self.settings["auto_import"] = self.ck_auto.isChecked()
        S.save(self.settings)

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "ドライブの shogi_nnue フォルダを選ぶ", str(self.drive_dir() or Path.home()))
        if d:
            self.ed_drive.setText(d)
            self.save_settings()

    def detect(self):
        d = M.detect_drive_dir()
        if d:
            self.ed_drive.setText(str(d))
            self.save_settings()
            self.logbox.log(f"見つけました：{d}")
        else:
            self.logbox.log("Google ドライブのフォルダが見つかりません。パソコン版 Google ドライブを入れて、ログインしてください")

    def _need_drive(self):
        d = self.drive_dir()
        if not d or not d.parent.exists():
            QMessageBox.warning(self, "ドライブ", "ドライブの shogi_nnue フォルダを設定してください（「自動で探す」か「選ぶ…」）")
            return None
        self.save_settings()
        d.mkdir(parents=True, exist_ok=True)
        return d

    def refresh_data_list(self):
        self.cb_data.clear()
        if DATA_DIR.exists():
            for p in sorted(DATA_DIR.iterdir()):
                if p.is_dir() and any(p.glob("*.bin")):
                    self.cb_data.addItem(p.name, str(p))
        if self.cb_data.count() == 0:
            self.cb_data.addItem("（教師データがまだありません）", "")

    def export_code(self):
        d = self._need_drive()
        if not d:
            return
        try:
            code = M.export_code_to_drive(d)
            self.logbox.log(f"学習コードを書き出しました：{code}")
            self.logbox.log(f"ノートブック：{d / 'train_nnue_colab.ipynb'}（Colab で開いてください）")
        except OSError as e:
            self.logbox.log(f"書き出せませんでした：{e}")

    def export_data(self):
        src = self.cb_data.currentData()
        d = self._need_drive()
        if not d or not src:
            return
        try:
            dst, n = M.export_data_to_drive(src, d)
            self.logbox.log(f"{n} 個のファイルを送りました：{dst}（ドライブへの同期には時間がかかります）")
            self.logbox.log(f"ノートブックの SELFPLAY_NAME に '{Path(src).name}' と書いてください")
        except OSError as e:
            self.logbox.log(f"送れませんでした：{e}")

    def import_models(self, quiet):
        d = self.drive_dir()
        if not d or not d.exists():
            if not quiet:
                self._need_drive()
            return
        try:
            added, skipped = M.import_new_models(d)
        except OSError as e:
            self.logbox.log(f"取り込めませんでした：{e}")
            return
        for name in added:
            self.logbox.log(f"新しいモデルを取り込みました：{name}")
        for name, why in skipped:
            if not quiet:
                self.logbox.log(f"取り込まなかった：{name}（{why}）")
        if not added and not quiet:
            self.logbox.log("新しいモデルはありませんでした")
        if added:
            self.imported.emit(added)


class GensfenPage(QWidget):
    """自己対局で教師データを作る（段階3）。止めても同じ設定で続きから再開できる。"""
    data_changed = Signal()

    def __init__(self, settings, current_model):
        super().__init__()
        self.settings = settings
        self.current_model = current_model  # 今選んでいるモデルを返す関数
        g = settings.get("gensfen", {})
        self.ed_name = QLineEdit(g.get("name", "selfplay_gen1"))
        self.sp_count = QSpinBox()
        self.sp_count.setRange(1000, 1_000_000_000)
        self.sp_count.setSingleStep(100000)
        self.sp_count.setValue(int(g.get("count", 1000000)))
        self.sp_depth = QSpinBox()
        self.sp_depth.setRange(1, 20)
        self.sp_depth.setValue(int(g.get("depth", 6)))
        self.sp_threads = QSpinBox()
        self.sp_threads.setRange(1, max(1, os.cpu_count() or 1))
        self.sp_threads.setValue(min(int(g.get("threads", 4)), max(1, os.cpu_count() or 1)))
        self.sp_random = QSpinBox()
        self.sp_random.setRange(0, 40)
        self.sp_random.setValue(int(g.get("random_moves", 8)))
        self.sp_seed = QSpinBox()
        self.sp_seed.setRange(0, 1_000_000)
        self.sp_seed.setValue(int(g.get("seed", 1)))
        self.lb_model = QLabel()
        form = QFormLayout()
        form.addRow("名前（data/nnue/ の下のフォルダ）", self.ed_name)
        form.addRow("使うモデル", self.lb_model)
        form.addRow("作る局面数", self.sp_count)
        form.addRow("1手ごとの探索の深さ", self.sp_depth)
        form.addRow("同時に動かす対局の数（スレッド）", self.sp_threads)
        form.addRow("最初にランダムに指す手数", self.sp_random)
        form.addRow("乱数の種", self.sp_seed)
        self.bt_start = QPushButton("開始（続きがあれば再開）")
        self.bt_stop = QPushButton("止める（今の対局を終えてから）")
        self.bt_start.clicked.connect(self.start)
        self.bt_stop.clicked.connect(self.stop)
        self.bt_stop.setEnabled(False)
        self.progress = QProgressBar()
        self.lb_prog = QLabel("")
        self.logbox = LogBox()
        bl = QHBoxLayout()
        bl.addWidget(self.bt_start)
        bl.addWidget(self.bt_stop)
        note = QLabel("Mac はいつでも使える前提なので、長時間動かしてかまいません。電源につないで動かしてください。"
                      "途中で止めても、同じ名前で「開始」を押せば続きから作ります。")
        note.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addWidget(note)
        lay.addLayout(form)
        lay.addLayout(bl)
        lay.addWidget(self.progress)
        lay.addWidget(self.lb_prog)
        lay.addWidget(self.logbox, 1)
        self.proc = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.refresh_model()

    def out_path(self):
        return DATA_DIR / self.ed_name.text().strip() / "g.bin"

    def refresh_model(self):
        m = self.current_model()
        self.lb_model.setText(Path(m).name if m else "駒の点数（評価関数なし）")

    def start(self):
        name = self.ed_name.text().strip()
        if not name or "/" in name or name.startswith("."):
            QMessageBox.warning(self, "名前", "フォルダの名前を入れてください（/ は使えません）")
            return
        if not ENGINE.exists():
            QMessageBox.warning(self, "エンジン", "エンジンがありません。Setup.command でビルドしてください")
            return
        self.settings["gensfen"] = {"name": name, "count": self.sp_count.value(), "depth": self.sp_depth.value(),
                                    "threads": self.sp_threads.value(), "random_moves": self.sp_random.value(),
                                    "seed": self.sp_seed.value()}
        S.save(self.settings)
        out = self.out_path()
        out.parent.mkdir(parents=True, exist_ok=True)
        args = ["gensfen", "--out", str(out), "--count", str(self.sp_count.value()), "--depth", str(self.sp_depth.value()),
                "--threads", str(self.sp_threads.value()), "--random-moves", str(self.sp_random.value()),
                "--seed", str(self.sp_seed.value())]
        m = self.current_model()
        if m:
            args += ["--eval", m]
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self.read_output)
        self.proc.finished.connect(self.on_finished)
        self.proc.start(str(ENGINE), args)
        self.logbox.log("開始：" + " ".join(args))
        self.bt_start.setEnabled(False)
        self.bt_stop.setEnabled(True)
        self.timer.start(2000)

    def stop(self):
        stop_file = Path(str(self.out_path()) + ".stop")
        stop_file.write_text("")
        self.logbox.log("止める合図を出しました（今の対局が終わると止まります）")
        self.bt_stop.setEnabled(False)

    def read_output(self):
        if self.proc:
            self.logbox.log(bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace"))

    def poll(self):
        p = Path(str(self.out_path()) + ".progress.json")
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError):
            return
        total = self.sp_count.value()
        self.progress.setMaximum(total)
        self.progress.setValue(min(int(d.get("records", 0)), total))
        self.lb_prog.setText(f"{d.get('games', 0):,} 局 / {d.get('records', 0):,} 局面")

    def on_finished(self, code, _status):
        self.poll()
        self.timer.stop()
        self.logbox.log(f"終わりました（終了コード {code}）")
        self.bt_start.setEnabled(True)
        self.bt_stop.setEnabled(False)
        self.proc = None
        self.data_changed.emit()

    def shutdown(self):
        """アプリを閉じるとき：動いていれば止める合図を出す（対局を終えてから止まる）。"""
        if self.proc is not None:
            Path(str(self.out_path()) + ".stop").write_text("")
            self.proc.waitForFinished(30000)


class ConvertPage(QWidget):
    """KIF・CSA の棋譜を学習用の局面ファイルに変換する（段階2の準備を Mac で行うとき）。"""
    data_changed = Signal()

    def __init__(self):
        super().__init__()
        self.ed_in = QLineEdit()
        bt_in = QPushButton("選ぶ…")
        bt_in.clicked.connect(self.browse)
        self.ed_name = QLineEdit("kifu1")
        self.ck_draws = QCheckBox("千日手の引き分けも使う")
        self.bt_run = QPushButton("変換する")
        self.bt_run.clicked.connect(self.run)
        il = QHBoxLayout()
        il.addWidget(self.ed_in, 1)
        il.addWidget(bt_in)
        form = QFormLayout()
        form.addRow("棋譜のフォルダ", il)
        form.addRow("名前（data/nnue/ の下のフォルダ）", self.ed_name)
        form.addRow("", self.ck_draws)
        note = QLabel("平手・勝敗がはっきりした対局（投了・詰み・入玉宣言）だけを使い、16手目まで・王手・駒の取り合いの途中・"
                      "重複した局面を除きます。対局単位で学習用・確認用・テスト用に分け、除いた対局と理由は excluded.csv に残します。\n"
                      "floodgate の棋譜は大きいので、ふつうは Colab のノートブックの中で変換します（Mac のディスクを使わずに済む）。")
        note.setWordWrap(True)
        self.logbox = LogBox()
        lay = QVBoxLayout(self)
        lay.addWidget(note)
        lay.addLayout(form)
        lay.addWidget(self.bt_run)
        lay.addWidget(self.logbox, 1)
        self.proc = None

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "棋譜のフォルダを選ぶ", str(Path.home()))
        if d:
            self.ed_in.setText(d)

    def run(self):
        src, name = self.ed_in.text().strip(), self.ed_name.text().strip()
        if not src or not name:
            QMessageBox.warning(self, "変換", "棋譜のフォルダと名前を入れてください")
            return
        args = ["-m", "nnue.convert", "--input", src, "--out", str(DATA_DIR / name)]
        if self.ck_draws.isChecked():
            args.append("--draws")
        self.proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONPATH", str(SRC_DIR))
        self.proc.setProcessEnvironment(env)
        self.proc.setWorkingDirectory(str(APP_DIR))
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(
            lambda: self.logbox.log(bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")))
        self.proc.finished.connect(self.on_finished)
        self.proc.start(sys.executable, args)
        self.bt_run.setEnabled(False)
        self.logbox.log("変換を始めました")

    def on_finished(self, code, _status):
        self.logbox.log(f"終わりました（終了コード {code}）。出力：{DATA_DIR / self.ed_name.text().strip()}")
        self.bt_run.setEnabled(True)
        self.data_changed.emit()


class TrainTab(QWidget):
    def __init__(self, settings, current_model):
        super().__init__()
        self.models = ModelsPage()
        self.colab = ColabPage(settings)
        self.gensfen = GensfenPage(settings, current_model)
        self.convert = ConvertPage()
        self.colab.imported.connect(lambda _: self.models.reload())
        self.gensfen.data_changed.connect(self.colab.refresh_data_list)
        self.convert.data_changed.connect(self.colab.refresh_data_list)
        tabs = QTabWidget()
        tabs.addTab(self.models, "モデル")
        tabs.addTab(self.colab, "Colab で学習")
        tabs.addTab(self.gensfen, "教師データ作り")
        tabs.addTab(self.convert, "棋譜の変換")
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
