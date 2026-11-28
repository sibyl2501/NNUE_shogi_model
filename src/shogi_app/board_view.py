"""将棋盤の表示とクリックでの指し手の入力。

ルール（どの手が指せるか）は cshogi に任せる。画面は「選んだ駒の行き先」を cshogi の合法手から光らせるだけ。
升の番号は cshogi・エンジンと同じ（筋 × 9 ＋ 段、1一 = 0）。画面の左上は 9一（先手から見た向き）。
"""

import cshogi
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QMessageBox, QSizePolicy, QWidget

from .notation import HAND_NAMES, PIECE_KANJI

BOARD_COLOR = QColor("#E9C77B")
LINE_COLOR = QColor("#3B2A14")
KOMA_COLOR = QColor("#F6E3B4")
SELECT_COLOR = QColor(80, 160, 255, 110)
TARGET_COLOR = QColor(80, 200, 120, 110)
LAST_COLOR = QColor(255, 120, 60, 90)
KANJI_FILE = "９８７６５４３２１"
KANJI_RANK = "一二三四五六七八九"
FONT_FAMILIES = ["Hiragino Mincho ProN", "Hiragino Sans", "Yu Mincho", "Noto Serif CJK JP", "WenQuanYi Zen Hei"]


class BoardView(QWidget):
    move_selected = Signal(int)  # 人が選んだ手（cshogi の指し手）

    def __init__(self, parent=None):
        super().__init__(parent)
        self.board = cshogi.Board()
        self.flipped = False
        self.interactive = False
        self.last_move = None
        self.sel = None        # ("sq", 升) か ("hand", 持ち駒の番号 0〜6)
        self.targets = set()
        self._hand_rects = []  # (QRectF, 色, 持ち駒の番号)
        self.setMinimumSize(480, 400)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    # ---- 外から使う ----
    def set_board(self, board, last_move=None):
        self.board = board.copy()
        self.last_move = last_move
        self.sel = None
        self.targets = set()
        self.update()

    def set_flipped(self, flipped):
        self.flipped = flipped
        self.update()

    # ---- 位置の計算 ----
    def _geom(self):
        w, h = self.width(), self.height()
        # 横：持ち駒(2) ＋ 盤(9) ＋ 段の数字(0.7) ＋ 持ち駒(2)、縦：筋の数字(0.7) ＋ 盤(9) ＋ 先手の見出し(0.7)
        cell = min(w / 13.7, h / 10.4)
        left = (w - cell * 13.7) / 2 + cell * 2
        top = (h - cell * 10.4) / 2 + cell * 0.7
        return cell, left, top

    def _sq_at_cell(self, col, row):
        f, r = (8 - col, row) if not self.flipped else (col, 8 - row)
        return f * 9 + r

    def _cell_of_sq(self, sq):
        f, r = divmod(sq, 9)
        return (8 - f, r) if not self.flipped else (f, 8 - r)

    # ---- 描画 ----
    def _font(self, px, bold=False):
        f = QFont()
        f.setFamilies(FONT_FAMILIES)
        f.setPixelSize(max(int(px), 6))
        f.setBold(bold)
        return f

    def _draw_koma(self, p, rect, pc, upside_down):
        pt = pc & 15
        p.save()
        p.translate(rect.center())
        if upside_down:
            p.rotate(180)
        w, h = rect.width() * 0.86, rect.height() * 0.92
        poly = QPolygonF([QPointF(0, -h / 2), QPointF(w * 0.38, -h * 0.32), QPointF(w / 2, h / 2),
                          QPointF(-w / 2, h / 2), QPointF(-w * 0.38, -h * 0.32)])
        p.setPen(QPen(LINE_COLOR, 1))
        p.setBrush(KOMA_COLOR)
        p.drawPolygon(poly)
        p.setPen(QColor("#C0281E") if pt > 8 else QColor("#111111"))
        p.setFont(self._font(rect.height() * 0.55, bold=pt in (8, 13, 14)))
        text = PIECE_KANJI[pt]
        if pt == 8 and not (pc & 16):
            text = "王"   # 先手の玉は「王」、後手は「玉」（よくある書き分け）
        p.drawText(QRectF(-w / 2, -h / 2 + h * 0.06, w, h), Qt.AlignCenter, text)
        p.restore()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cell, left, top = self._geom()
        b = self.board
        p.fillRect(self.rect(), QColor("#F4F1EA"))
        board_rect = QRectF(left, top, cell * 9, cell * 9)
        p.fillRect(board_rect.adjusted(-cell * 0.15, -cell * 0.15, cell * 0.15, cell * 0.15), BOARD_COLOR)

        # 光らせる升
        def fill(sq, color):
            c, r = self._cell_of_sq(sq)
            p.fillRect(QRectF(left + c * cell, top + r * cell, cell, cell), color)

        if self.last_move:
            fill(cshogi.move_to(self.last_move), LAST_COLOR)
        if self.sel and self.sel[0] == "sq":
            fill(self.sel[1], SELECT_COLOR)
        for t in self.targets:
            fill(t, TARGET_COLOR)

        # 線と星
        p.setPen(QPen(LINE_COLOR, 1.2))
        for i in range(10):
            p.drawLine(QPointF(left + i * cell, top), QPointF(left + i * cell, top + 9 * cell))
            p.drawLine(QPointF(left, top + i * cell), QPointF(left + 9 * cell, top + i * cell))
        p.setBrush(LINE_COLOR)
        for x in (3, 6):
            for y in (3, 6):
                p.drawEllipse(QPointF(left + x * cell, top + y * cell), cell * 0.05, cell * 0.05)

        # 筋・段の数字
        p.setPen(QColor("#333333"))
        p.setFont(self._font(cell * 0.32))
        for c in range(9):
            label = KANJI_FILE[c] if not self.flipped else KANJI_FILE[8 - c]
            p.drawText(QRectF(left + c * cell, top - cell * 0.62, cell, cell * 0.5), Qt.AlignCenter, label)
        for r in range(9):
            label = KANJI_RANK[r] if not self.flipped else KANJI_RANK[8 - r]
            p.drawText(QRectF(left + 9 * cell + cell * 0.12, top + r * cell, cell * 0.5, cell), Qt.AlignCenter, label)

        # 駒
        for sq in range(81):
            pc = b.piece(sq)
            if not pc:
                continue
            c, r = self._cell_of_sq(sq)
            white = bool(pc & 16)
            self._draw_koma(p, QRectF(left + c * cell, top + r * cell, cell, cell), pc, white != self.flipped)

        # 持ち駒：上側（ふつうは後手）を左上に、下側（先手）を右下に並べる
        self._hand_rects = []
        hands = b.pieces_in_hand
        for color in (0, 1):
            at_bottom = (color == 0) != self.flipped
            x = left + 9 * cell + cell * 0.75 if at_bottom else left - cell * 1.85
            y0 = top + 9 * cell - cell if at_bottom else top
            p.setPen(QColor("#333333"))
            p.setFont(self._font(cell * 0.3, bold=True))
            head = ("☗先手" if color == 0 else "☖後手")
            hy = top + 9 * cell + cell * 0.05 if at_bottom else top - cell * 0.62
            p.drawText(QRectF(x, hy, cell * 1.8, cell * 0.5), Qt.AlignLeft | Qt.AlignVCenter, head)
            k = 0
            for idx in range(6, -1, -1):  # 飛 角 金 銀 桂 香 歩 の順
                n = hands[color][idx]
                if not n:
                    continue
                yy = y0 - k * cell * 0.95 if at_bottom else y0 + k * cell * 0.95
                rect = QRectF(x, yy, cell, cell)
                if self.sel == ("hand", idx) and color == b.turn:
                    p.fillRect(rect, SELECT_COLOR)
                pc_code = [1, 2, 3, 4, 7, 5, 6][idx] | (16 if color else 0)
                self._draw_koma(p, rect, pc_code, not at_bottom)
                if n > 1:
                    p.setPen(QColor("#111111"))
                    p.setFont(self._font(cell * 0.34, bold=True))
                    p.drawText(QRectF(x + cell * 0.95, yy, cell * 0.8, cell), Qt.AlignLeft | Qt.AlignVCenter, f"×{n}")
                self._hand_rects.append((rect, color, idx))
                k += 1
        p.end()

    # ---- クリック ----
    def mousePressEvent(self, ev):
        if not self.interactive:
            return
        pos = ev.position()
        b = self.board
        for rect, color, idx in self._hand_rects:
            if rect.contains(pos) and color == b.turn:
                self.sel = ("hand", idx)
                self.targets = {cshogi.move_to(m) for m in b.legal_moves
                                if cshogi.move_is_drop(m) and cshogi.move_drop_hand_piece(m) == idx}
                self.update()
                return
        cell, left, top = self._geom()
        c = int((pos.x() - left) // cell)
        r = int((pos.y() - top) // cell)
        if not (0 <= c < 9 and 0 <= r < 9):
            self.sel, self.targets = None, set()
            self.update()
            return
        sq = self._sq_at_cell(c, r)
        if self.sel and sq in self.targets:
            self._choose(sq)
            return
        pc = b.piece(sq)
        if pc and ((pc & 16) != 0) == (b.turn == 1):
            self.sel = ("sq", sq)
            self.targets = {cshogi.move_to(m) for m in b.legal_moves
                            if not cshogi.move_is_drop(m) and cshogi.move_from(m) == sq}
        else:
            self.sel, self.targets = None, set()
        self.update()

    def candidate_moves(self, sel, to):
        """選んだ駒（sel）と行き先（to）に合う合法手の一覧（成る・成らないで 2 つになることがある）。"""
        out = []
        for m in self.board.legal_moves:
            if cshogi.move_to(m) != to:
                continue
            if sel[0] == "hand":
                if cshogi.move_is_drop(m) and cshogi.move_drop_hand_piece(m) == sel[1]:
                    out.append(m)
            elif not cshogi.move_is_drop(m) and cshogi.move_from(m) == sel[1]:
                out.append(m)
        return out

    def _choose(self, to):
        cands = self.candidate_moves(self.sel, to)
        self.sel, self.targets = None, set()
        self.update()
        if not cands:
            return
        if len(cands) == 2:
            promo = [m for m in cands if cshogi.move_is_promotion(m)][0]
            plain = [m for m in cands if not cshogi.move_is_promotion(m)][0]
            ans = QMessageBox.question(self, "成りますか？", "成りますか？", QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            self.move_selected.emit(promo if ans == QMessageBox.Yes else plain)
        else:
            self.move_selected.emit(cands[0])
