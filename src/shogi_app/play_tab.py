"""対局タブ：人がエンジンと指す。考えている間の評価値と読み筋を表示する。

勝敗の判定は cshogi で行う（エンジン自身の判定は信用しない、対局ツールと同じ考え方）。
- 指す手がない → 詰み（手番側の負け）
- 同一局面 4 回 → 千日手（連続王手なら王手をかけた側の負け）
- 入玉宣言 → 条件を満たしていれば宣言した側の勝ち
"""

import datetime

import cshogi
from cshogi import KIF
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QListWidget, QMessageBox, QPushButton, QRadioButton, QVBoxLayout, QWidget)

from . import settings as S
from .board_view import BoardView
from .engine_session import EngineSession
from .notation import move_to_ja, pv_to_ja, score_text, win_rate, black_score
from .settings import KIFU_DIR

SECONDS = [1, 3, 10]


class PlayTab(QWidget):
    send_to_analysis = Signal(str, list, str)  # (開始局面の SFEN, 指し手, 題名)

    def __init__(self, settings, engine: EngineSession, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.engine = engine
        self.board = cshogi.Board()
        self.moves = []
        self.counts = {}
        self.over = True
        self.result_text = ""
        self.req = None
        self.think_turn = 0

        self.view = BoardView()
        self.view.move_selected.connect(self.on_human_move)

        # 左：盤、右：操作と情報
        side = QVBoxLayout()
        g = QGroupBox("対局の設定")
        gl = QGridLayout(g)
        self.rb_black = QRadioButton("自分が先手")
        self.rb_white = QRadioButton("自分が後手")
        self.color_group = QButtonGroup(self)
        self.color_group.addButton(self.rb_black, 0)
        self.color_group.addButton(self.rb_white, 1)
        (self.rb_white if settings.get("human_color") == 1 else self.rb_black).setChecked(True)
        self.cb_time = QComboBox()
        for s in SECONDS:
            self.cb_time.addItem(f"1手 {s} 秒", s)
        self.cb_time.setCurrentIndex(max(0, SECONDS.index(settings.get("play_seconds", 1)) if settings.get("play_seconds", 1) in SECONDS else 0))
        gl.addWidget(self.rb_black, 0, 0)
        gl.addWidget(self.rb_white, 0, 1)
        gl.addWidget(QLabel("エンジンの考える時間"), 1, 0)
        gl.addWidget(self.cb_time, 1, 1)
        self.bt_new = QPushButton("新しい対局")
        self.bt_new.clicked.connect(self.new_game)
        gl.addWidget(self.bt_new, 2, 0, 1, 2)
        side.addWidget(g)

        bl = QHBoxLayout()
        self.bt_undo = QPushButton("待った")
        self.bt_resign = QPushButton("投了")
        self.bt_declare = QPushButton("入玉宣言")
        self.bt_undo.clicked.connect(self.undo)
        self.bt_resign.clicked.connect(self.resign)
        self.bt_declare.clicked.connect(self.declare)
        for bt in (self.bt_undo, self.bt_resign, self.bt_declare):
            bl.addWidget(bt)
        side.addLayout(bl)

        info = QGroupBox("エンジンの考え")
        il = QVBoxLayout(info)
        self.lb_status = QLabel("「新しい対局」を押してください")
        self.lb_status.setWordWrap(True)
        self.lb_score = QLabel("評価値（先手から見て）：—")
        self.lb_score.setStyleSheet("font-size: 16px; font-weight: bold;")
        self.lb_depth = QLabel("深さ —　局面数 —")
        self.lb_pv = QLabel("読み筋：—")
        self.lb_pv.setWordWrap(True)
        self.lb_pv.setMinimumHeight(48)
        self.lb_pv.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        for w in (self.lb_status, self.lb_score, self.lb_depth, self.lb_pv):
            il.addWidget(w)
        side.addWidget(info)

        kg = QGroupBox("棋譜")
        kl = QVBoxLayout(kg)
        self.kifu_list = QListWidget()
        kl.addWidget(self.kifu_list)
        kb = QHBoxLayout()
        self.bt_save = QPushButton("棋譜を保存")
        self.bt_send = QPushButton("棋譜解析へ送る")
        self.bt_save.clicked.connect(self.save_kifu)
        self.bt_send.clicked.connect(lambda: self.send_to_analysis.emit(cshogi.Board().sfen(), [cshogi.move_to_usi(m) for m in self.moves], "この対局"))
        kb.addWidget(self.bt_save)
        kb.addWidget(self.bt_send)
        kl.addLayout(kb)
        side.addWidget(kg, 1)

        lay = QHBoxLayout(self)
        lay.addWidget(self.view, 3)
        sidew = QWidget()
        sidew.setLayout(side)
        sidew.setMaximumWidth(420)
        lay.addWidget(sidew, 2)

        engine.info.connect(self.on_info)
        engine.finished.connect(self.on_done)
        engine.failed.connect(self.on_failed)
        self.view.set_board(self.board)
        self.update_buttons()

    # ---- 状態 ----
    @property
    def human_color(self):
        return self.color_group.checkedId()

    def position_cmd(self):
        return "startpos" + (" moves " + " ".join(cshogi.move_to_usi(m) for m in self.moves) if self.moves else "")

    def update_buttons(self):
        human_turn = not self.over and self.board.turn == self.human_color and self.req is None
        self.view.interactive = human_turn
        self.bt_undo.setEnabled(bool(self.moves) and self.req is None)
        self.bt_resign.setEnabled(human_turn)
        self.bt_declare.setEnabled(human_turn and self.board.is_nyugyoku())
        self.bt_send.setEnabled(bool(self.moves))
        self.bt_save.setEnabled(bool(self.moves))

    def refresh_kifu(self):
        self.kifu_list.clear()
        b = cshogi.Board()
        prev = None
        for i, m in enumerate(self.moves):
            self.kifu_list.addItem(f"{i + 1:>3}  {move_to_ja(m, prev, b.turn)}")
            b.push(m)
            prev = m
        if self.over and self.result_text:
            self.kifu_list.addItem(f"    {self.result_text}")
        self.kifu_list.scrollToBottom()

    # ---- 対局の流れ ----
    def new_game(self):
        if self.req is not None:
            self.engine.stop()
        self.settings["human_color"] = self.human_color
        self.settings["play_seconds"] = self.cb_time.currentData()
        S.save(self.settings)
        self.board = cshogi.Board()
        self.moves = []
        self.counts = {self.board.zobrist_hash(): 1}
        self.over = False
        self.result_text = ""
        self.req = None
        self.engine.new_game()
        self.view.set_flipped(self.human_color == 1)
        self.view.set_board(self.board)
        self.refresh_kifu()
        self.lb_status.setText("対局中")
        if self.board.turn != self.human_color:
            self.engine_turn()
        self.update_buttons()

    def push(self, m):
        prev = self.moves[-1] if self.moves else None
        self.board.push(m)
        self.moves.append(m)
        k = self.board.zobrist_hash()
        self.counts[k] = self.counts.get(k, 0) + 1
        self.view.set_board(self.board, m)
        self.refresh_kifu()
        _ = prev
        self.check_end()

    def finish(self, text):
        self.over = True
        self.result_text = text
        self.lb_status.setText("終局：" + text)
        self.refresh_kifu()
        self.update_buttons()

    def check_end(self):
        b = self.board
        if b.is_game_over():
            winner = "後手" if b.turn == 0 else "先手"
            self.finish(f"まで{len(self.moves)}手で{winner}の勝ち（詰み）")
            return True
        if self.counts.get(b.zobrist_hash(), 0) >= 4:
            rep = b.is_draw(len(self.moves) + 1)
            mover = "先手" if b.turn == 1 else "後手"   # 今指した側
            other = "後手" if mover == "先手" else "先手"
            if rep == cshogi.REPETITION_WIN:
                self.finish(f"連続王手の千日手で{other}の勝ち")
            elif rep == cshogi.REPETITION_LOSE:
                self.finish(f"連続王手の千日手で{mover}の勝ち")
            else:
                self.finish("千日手（引き分け）")
            return True
        if len(self.moves) >= 512:
            self.finish("手数の上限で引き分け")
            return True
        return False

    def on_human_move(self, m):
        if self.over or self.board.turn != self.human_color:
            return
        self.push(m)
        if not self.over:
            self.engine_turn()
        self.update_buttons()

    def engine_turn(self):
        sec = self.cb_time.currentData()
        self.think_turn = self.board.turn
        self.lb_status.setText("エンジンが考えています…")
        self.req = self.engine.go(self.position_cmd(), byoyomi=sec * 1000)
        if self.req == -1:
            self.req = None
            self.lb_status.setText("エンジンがほかの仕事中です。少し待ってからもう一度")
        self.update_buttons()

    def show_info(self, d, turn):
        if "cp" in d or "mate" in d:
            text = score_text(d.get("cp"), d.get("mate"), turn)
            v = black_score(d.get("cp"), d.get("mate"), turn)
            rate = f"（先手の勝率 {win_rate(v) * 100:.0f}%）" if v is not None and d.get("mate") is None else ""
            self.lb_score.setText(f"評価値（先手から見て）：{text} {rate}")
        if "depth" in d:
            self.lb_depth.setText(f"深さ {d.get('depth')}　局面数 {d.get('nodes', 0):,}")
        if "pv" in d:
            self.lb_pv.setText("読み筋：" + pv_to_ja(self.board, d["pv"]))

    def on_info(self, rid, d):
        if rid == self.req:
            self.show_info(d, self.think_turn)

    def on_done(self, rid, r):
        if rid != self.req:
            return
        self.req = None
        if self.over:
            self.update_buttons()
            return
        if r.bestmove == "resign":
            self.finish(f"まで{len(self.moves)}手でエンジンの投了。あなたの勝ち")
        elif r.bestmove == "win":
            if self.board.is_nyugyoku():
                self.finish("エンジンの入玉宣言（エンジンの勝ち）")
            else:
                self.finish("エンジンの入玉宣言が条件を満たしていない（あなたの勝ち）")
        else:
            m = self.board.move_from_usi(r.bestmove)
            if not m or not self.board.is_legal(m):
                self.finish(f"エンジンが反則の手 {r.bestmove} を指した（あなたの勝ち）")
            else:
                self.push(m)
                if not self.over:
                    self.lb_status.setText("あなたの番です")
        self.update_buttons()

    def on_failed(self, rid, msg):
        if rid != self.req:
            return
        self.req = None
        self.lb_status.setText("エンジンが止まりました：" + msg)
        self.update_buttons()

    def undo(self):
        if self.req is not None or not self.moves:
            return
        # 自分の番に戻るまで戻す（エンジンの手と自分の手の 2 手）
        n = 1 if self.over and self.board.turn != self.human_color else 2
        n = min(n, len(self.moves))
        for _ in range(n):
            k = self.board.zobrist_hash()
            self.counts[k] = self.counts.get(k, 1) - 1
            self.board.pop()
            self.moves.pop()
        self.over = False
        self.result_text = ""
        if self.board.turn != self.human_color:
            # 自分が後手で 1 手目まで戻ったとき
            self.view.set_board(self.board, self.moves[-1] if self.moves else None)
            self.refresh_kifu()
            self.engine_turn()
            return
        self.view.set_board(self.board, self.moves[-1] if self.moves else None)
        self.refresh_kifu()
        self.lb_status.setText("あなたの番です（待った）")
        self.update_buttons()

    def resign(self):
        if QMessageBox.question(self, "投了", "投了しますか？") == QMessageBox.Yes:
            self.finish(f"まで{len(self.moves)}手であなたの投了（エンジンの勝ち）")

    def declare(self):
        if self.board.is_nyugyoku():
            self.finish("あなたの入玉宣言（あなたの勝ち）")
        else:
            QMessageBox.information(self, "入玉宣言", "入玉宣言の条件（27点法）をまだ満たしていません")

    def save_kifu(self):
        KIFU_DIR.mkdir(parents=True, exist_ok=True)
        path = KIFU_DIR / (datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + ".kif")
        names = ["あなた", "NNUEエンジン"] if self.human_color == 0 else ["NNUEエンジン", "あなた"]
        e = KIF.Exporter(str(path))
        e.header(names, datetime.datetime.now())
        for m in self.moves:
            e.move(m)
        if self.over:
            t = self.result_text
            if "投了" in t:
                e.end("resign")
            elif "千日手" in t and "連続" not in t:
                e.end("sennichite")
            elif "入玉宣言" in t and "満たしていない" not in t:
                e.end("win")
            elif "詰み" in t:
                e.end("resign")
        e.close()
        self.lb_status.setText(f"棋譜を保存しました：{path}")
        return path
