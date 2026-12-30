"""棋譜解析タブ：KIF・CSA の棋譜を読み、各局面をエンジンに決まった時間ずつ読ませて形勢グラフを描く。

グラフは 2 本：エンジンの評価値（青）と駒の点数（灰）。
評価関数（モデル）を選んでいないときは、エンジンは駒の点数＋探索で動く。
評価値はすべて先手から見た値（プラス＝先手が有利）。
"""

import cshogi
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel, QListWidget, QMessageBox,
                               QPushButton, QSplitter, QVBoxLayout, QWidget)

from nnue.convert import parse_kifu_file
from nnue.dataset import material_eval
from nnue.records import record_from_board

from . import settings as S
from .board_view import BoardView
from .engine_session import EngineSession
from .notation import black_score, move_to_ja, pv_to_ja
from .settings import KIFU_DIR

LIMIT = 3000  # グラフの縦の範囲（これを超える値は端に寄せる）


class EvalGraph(QWidget):
    clicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.engine_vals = []
        self.material_vals = []
        self.selected = 0
        self.setMinimumHeight(170)

    def set_data(self, engine_vals, material_vals, selected):
        self.engine_vals, self.material_vals, self.selected = engine_vals, material_vals, selected
        self.update()

    def _x(self, i, n, r):
        return r.left() + (r.width() * i / max(n - 1, 1))

    def _y(self, v, r):
        v = max(min(v, LIMIT), -LIMIT)
        return r.center().y() - v / LIMIT * r.height() / 2

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(36, 10, -10, -18)
        p.fillRect(self.rect(), QColor("#FFFFFF"))
        p.setPen(QPen(QColor("#DDDDDD"), 1))
        for v in (-2000, -1000, 1000, 2000):
            p.drawLine(QPointF(r.left(), self._y(v, r)), QPointF(r.right(), self._y(v, r)))
        p.setPen(QPen(QColor("#888888"), 1))
        p.drawLine(QPointF(r.left(), r.center().y()), QPointF(r.right(), r.center().y()))
        p.setPen(QColor("#666666"))
        for v, t in ((LIMIT, "先手+"), (0, "0"), (-LIMIT, "後手+")):
            p.drawText(QRectF(0, self._y(v, r) - 8, 34, 16), Qt.AlignRight | Qt.AlignVCenter, t)
        n = max(len(self.engine_vals), len(self.material_vals))
        if n == 0:
            p.drawText(r, Qt.AlignCenter, "棋譜を読み込んで「解析を始める」を押すと、ここに形勢グラフが出ます")
            return
        for vals, color, width in ((self.material_vals, QColor("#AAAAAA"), 1.5), (self.engine_vals, QColor("#2F6FDE"), 2.2)):
            pts = [QPointF(self._x(i, n, r), self._y(v, r)) for i, v in enumerate(vals) if v is not None]
            if len(pts) >= 2:
                p.setPen(QPen(color, width))
                p.drawPolyline(QPolygonF(pts))
        x = self._x(self.selected, n, r)
        p.setPen(QPen(QColor("#E05030"), 1.5))
        p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
        p.setPen(QColor("#2F6FDE"))
        p.drawText(QRectF(r.left(), r.bottom() + 2, 200, 16), Qt.AlignLeft, "━ エンジン")
        p.setPen(QColor("#999999"))
        p.drawText(QRectF(r.left() + 90, r.bottom() + 2, 200, 16), Qt.AlignLeft, "━ 駒の点数")

    def mousePressEvent(self, ev):
        n = max(len(self.engine_vals), len(self.material_vals))
        if n == 0:
            return
        r = QRectF(self.rect()).adjusted(36, 10, -10, -18)
        i = round((ev.position().x() - r.left()) / max(r.width(), 1) * (n - 1))
        self.clicked.emit(max(0, min(n - 1, i)))


class AnalysisTab(QWidget):
    def __init__(self, settings, engine: EngineSession, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.engine = engine
        self.start_sfen = cshogi.Board().sfen()
        self.moves = []         # USI
        self.boards = [cshogi.Board()]
        self.engine_vals = [None]
        self.material_vals = [0]
        self.pvs = [[]]
        self.selected = 0
        self.running = False
        self.cur = 0
        self.req = None

        top = QHBoxLayout()
        self.bt_open = QPushButton("棋譜を開く…")
        self.bt_open.clicked.connect(self.open_file)
        self.lb_title = QLabel("棋譜：なし")
        self.cb_time = QComboBox()
        for ms in (200, 500, 1000, 3000):
            self.cb_time.addItem(f"1局面 {ms / 1000:g} 秒", ms)
        idx = self.cb_time.findData(settings.get("analysis_ms", 500))
        self.cb_time.setCurrentIndex(max(idx, 0))
        self.bt_run = QPushButton("解析を始める")
        self.bt_run.clicked.connect(self.toggle)
        top.addWidget(self.bt_open)
        top.addWidget(self.lb_title, 1)
        top.addWidget(self.cb_time)
        top.addWidget(self.bt_run)

        self.view = BoardView()
        self.graph = EvalGraph()
        self.graph.clicked.connect(self.select)
        self.move_list = QListWidget()
        self.move_list.currentRowChanged.connect(self.select)
        self.lb_pv = QLabel("読み筋：—")
        self.lb_pv.setWordWrap(True)
        self.lb_status = QLabel("")

        right = QVBoxLayout()
        right.addWidget(QLabel("指し手と評価値（先手から見て）"))
        right.addWidget(self.move_list, 1)
        right.addWidget(self.lb_pv)
        rw = QWidget()
        rw.setLayout(right)
        split = QSplitter()
        split.addWidget(self.view)
        split.addWidget(rw)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        lay.addWidget(self.graph)
        lay.addWidget(self.lb_status)

        engine.finished.connect(self.on_done)
        engine.failed.connect(self.on_failed)
        self.refresh()

    # ---- 棋譜の読み込み ----
    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "棋譜を開く", str(KIFU_DIR), "棋譜 (*.kif *.kifu *.csa);;すべて (*)")
        if not path:
            return
        try:
            games = parse_kifu_file(path)
        except Exception as e:
            QMessageBox.warning(self, "読めません", f"棋譜を読めませんでした：{e}")
            return
        if not games:
            QMessageBox.warning(self, "読めません", "対局が入っていません")
            return
        _, sfen, moves, _, endgame = games[0]
        self.set_game(sfen, [cshogi.move_to_usi(m) for m in moves], path.rsplit("/", 1)[-1] + (f"（{endgame}）" if endgame else ""))

    def set_game(self, sfen, moves, title):
        self.stop()
        self.start_sfen = sfen
        b = cshogi.Board(sfen)
        self.boards = [b.copy()]
        ok_moves = []
        for u in moves:
            m = b.move_from_usi(u)
            if not m or not b.is_legal(m):
                break
            b.push(m)
            ok_moves.append(u)
            self.boards.append(b.copy())
        self.moves = ok_moves
        recs = np.array([record_from_board(x) for x in self.boards])
        mat = material_eval(recs)
        # material_eval は手番側から見た値なので、先手から見た値に直す
        self.material_vals = [int(v if x.turn == 0 else -v) for v, x in zip(mat, self.boards)]
        self.engine_vals = [None] * len(self.boards)
        self.pvs = [[] for _ in self.boards]
        self.lb_title.setText(f"棋譜：{title}（{len(self.moves)}手）")
        self.selected = 0
        self.refresh()

    # ---- 解析 ----
    def toggle(self):
        if self.running:
            self.stop()
        else:
            self.start()

    def start(self):
        if self.engine.busy:
            self.lb_status.setText("エンジンがほかの仕事中です")
            return
        self.settings["analysis_ms"] = self.cb_time.currentData()
        S.save(self.settings)
        self.running = True
        self.cur = 0
        self.bt_run.setText("止める")
        self.next_position()

    def stop(self):
        if self.running:
            self.running = False
            self.engine.stop()
            self.bt_run.setText("解析を始める")
            self.lb_status.setText("止めました")

    def next_position(self):
        while self.cur < len(self.boards) and self.engine_vals[self.cur] is not None:
            self.cur += 1
        if self.cur >= len(self.boards):
            self.running = False
            self.bt_run.setText("解析を始める")
            self.lb_status.setText("解析が終わりました")
            return
        if self.boards[self.cur].is_game_over():
            # 詰んでいる局面は読む必要がない（手番側の負け）
            self.engine_vals[self.cur] = -30000 if self.boards[self.cur].turn == 0 else 30000
            self.cur += 1
            self.refresh()
            self.next_position()
            return
        pos = f"sfen {self.start_sfen}" + (" moves " + " ".join(self.moves[:self.cur]) if self.cur else "")
        self.lb_status.setText(f"解析中… {self.cur}/{len(self.boards) - 1} 手目")
        self.req = self.engine.go(pos, movetime=self.cb_time.currentData())
        if self.req == -1:
            self.running = False
            self.bt_run.setText("解析を始める")
            self.lb_status.setText("エンジンがほかの仕事中です")

    def on_done(self, rid, r):
        if rid != self.req or not self.running:
            return
        b = self.boards[self.cur]
        v = black_score(r.score_cp, r.mate, b.turn)
        if r.bestmove == "win":
            v = 30000 if b.turn == 0 else -30000
        self.engine_vals[self.cur] = v if v is not None else 0
        self.pvs[self.cur] = r.pv
        self.cur += 1
        self.refresh(keep_row=True)
        self.next_position()

    def on_failed(self, rid, msg):
        if rid == self.req:
            self.running = False
            self.bt_run.setText("解析を始める")
            self.lb_status.setText("エンジンが止まりました：" + msg)

    # ---- 表示 ----
    def refresh(self, keep_row=False):
        row = self.selected
        self.move_list.blockSignals(True)
        self.move_list.clear()
        prev = None
        b = cshogi.Board(self.start_sfen)
        for i in range(len(self.boards)):
            v = self.engine_vals[i]
            vs = "" if v is None else (f"{v:+d}" if abs(v) < 30000 else ("先手勝ち" if v > 0 else "後手勝ち"))
            if i == 0:
                label = "開始局面"
            else:
                m = b.move_from_usi(self.moves[i - 1])
                label = f"{i:>3}  {move_to_ja(m, prev, b.turn)}"
                b.push(m)
                prev = m
            self.move_list.addItem(f"{label}　{vs}")
        self.move_list.setCurrentRow(row)
        self.move_list.blockSignals(False)
        self.graph.set_data(self.engine_vals, self.material_vals, self.selected)
        self.show_selected()

    def select(self, i):
        if i is None or i < 0 or i >= len(self.boards):
            return
        self.selected = i
        self.move_list.blockSignals(True)
        self.move_list.setCurrentRow(i)
        self.move_list.blockSignals(False)
        self.graph.set_data(self.engine_vals, self.material_vals, i)
        self.show_selected()

    def show_selected(self):
        i = self.selected
        b = self.boards[i]
        last = b.peek() if i > 0 else None
        self.view.set_board(b, last)
        pv = self.pvs[i]
        self.lb_pv.setText("読み筋：" + (pv_to_ja(b, pv) if pv else "—") + f"　（駒の点数 {self.material_vals[i]:+d}）")
