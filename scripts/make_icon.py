"""アプリのアイコンを描く（PySide6 が必要）。

    python scripts/make_icon.py 出力先
    iconutil -c icns 出力先/ShogiNNUE.iconset -o native/ShogiNNUE.icns

中央の玉と、盤上のほかの駒を結ぶ線で、HalfKP（玉の位置 × ほかの駒）を表す。
16・32 ピクセルでは線を省いて、駒だけを大きく描く。
"""

import sys, math, os
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPainterPathStroker, QTransform)
app = QGuiApplication([])
OUT = sys.argv[1]
INK, RED = QColor("#2B1B10"), QColor("#D5402B")

def squircle(cx, cy, r, n=5.0):
    p = QPainterPath()
    for i in range(361):
        t = math.radians(i); c, s = math.cos(t), math.sin(t)
        q = QPointF(cx + r * math.copysign(abs(c) ** (2 / n), c), cy + r * math.copysign(abs(s) ** (2 / n), s))
        p.moveTo(q) if i == 0 else p.lineTo(q)
    p.closeSubpath(); return p

def koma(cx, cy, h):
    w = h * 0.86
    pts = [(0, -.5), (.345, -.375), (.5, .5), (-.5, .5), (-.345, -.375)]
    pts = [QPointF(cx + x * w, cy + y * h) for x, y in pts]
    # 角を少し丸める
    p = QPainterPath(); k = h * .022
    for i, b in enumerate(pts):
        a, c = pts[i - 1], pts[(i + 1) % 5]
        def to(o):
            d = math.hypot(o.x() - b.x(), o.y() - b.y()); return QPointF(b.x() + (o.x() - b.x()) * k / d, b.y() + (o.y() - b.y()) * k / d)
        (p.moveTo if i == 0 else p.lineTo)(to(a)); p.quadTo(b, to(c))
    p.closeSubpath(); return p

def glyph(cx, cy, size):
    """玉の「王」の部分と、点の位置を返す（点は朱色の節として別に描く）。"""
    f = QFont("Hiragino Mincho ProN"); f.setWeight(QFont.Black); f.setPixelSize(int(size))
    p = QPainterPath(); p.addText(0, 0, f, "王"); r = p.boundingRect()
    p = QTransform().translate(cx - r.center().x(), cy - r.center().y()).map(p)
    return p, p.boundingRect()

def draw(detail):
    N = 1024; im = QImage(N, N, QImage.Format_ARGB32_Premultiplied); im.fill(0)
    g = QPainter(im); g.setRenderHint(QPainter.Antialiasing)
    R = 412 if detail else 470
    body = squircle(512, 512, R)
    if detail:
        g.setPen(Qt.NoPen)
        for i in range(24):  # 外側ほど薄い影
            g.setBrush(QColor(0, 0, 0, 4)); g.drawPath(QTransform().translate(0, 12).map(squircle(512, 512, R + 24 - 2 * i)))
    bg = QLinearGradient(0, 100, 0, 924); bg.setColorAt(0, QColor("#2C4A63")); bg.setColorAt(1, QColor("#13202E"))
    g.fillPath(body, bg); g.setClipPath(body)
    cx, cy, h = 512, 520, 560 if detail else 800
    if detail:
        step = 88; o = 512 - 4 * step
        g.setPen(QPen(QColor(255, 255, 255, 26), 3))
        for i in range(-1, 11):
            v = o + i * step; g.drawLine(QPointF(v, 0), QPointF(v, 1024)); g.drawLine(QPointF(0, v), QPointF(1024, v))
        # 盤上のほかの駒（節）と玉を結ぶ線
        nodes = [(0, 1), (0, 4), (0, 7), (2, 0), (6, 0), (8, 1), (8, 4), (8, 7)]
        for x, y in nodes:
            q = QPointF(o + x * step, o + y * step)
            g.setPen(QPen(QColor("#8FC1DE"), 7, Qt.SolidLine, Qt.RoundCap)); g.setOpacity(.55); g.drawLine(q, QPointF(cx, cy)); g.setOpacity(1)
            g.setPen(Qt.NoPen); g.setBrush(QColor("#BFE0F2")); g.drawEllipse(q, 19, 19)
    k = koma(cx, cy, h); g.setPen(Qt.NoPen)
    for i in range(12):
        g.setBrush(QColor(0, 0, 0, 13)); g.drawPath(QTransform().translate(0, 6 + i * 2).map(k))
    # 駒の厚み
    g.setBrush(QColor("#A9763A")); g.drawPath(QTransform().translate(0, h * .026).map(k))
    wood = QLinearGradient(cx - h * .4, cy - h * .5, cx + h * .4, cy + h * .5)
    wood.setColorAt(0, QColor("#FBE3B0")); wood.setColorAt(1, QColor("#E8BC74")); g.fillPath(k, wood)
    if detail:
        g.save(); g.setClipPath(k, Qt.IntersectClip); g.setBrush(Qt.NoBrush)
        for i in range(9):
            x = cx - h * .42 + i * h * .105; p = QPainterPath(QPointF(x, cy - h * .5))
            p.cubicTo(x + 14, cy - h * .15, x - 16, cy + h * .15, x + 8, cy + h * .52)
            g.setPen(QPen(QColor(176, 118, 52, 46), 5 if i % 2 else 3)); g.drawPath(p)
        g.restore()
    p, b = glyph(cx, cy + h * .055, h * (.58 if detail else .62)); g.setPen(Qt.NoPen)
    st = QPainterPathStroker(); st.setWidth(h * (.026 if detail else .055)); st.setJoinStyle(Qt.RoundJoin); p = p.united(st.createStroke(p)); g.setBrush(INK); g.drawPath(p)
    r = h * (.047 if detail else .07)
    q = QPointF(b.center().x() + b.width() * (.29 if detail else .33), b.top() + b.height() * .745)
    g.setBrush(RED); g.drawEllipse(q, r, r); g.end(); return im

full, small = draw(True), draw(False)
d = f"{OUT}/ShogiNNUE.iconset"; os.makedirs(d, exist_ok=True)
for s in (16, 32, 128, 256, 512):
    for m in (1, 2):
        px = s * m; im = small if px <= 32 else full
        while im.width() > px * 2: im = im.scaled(im.width() // 2, im.width() // 2, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        im.scaled(px, px, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).save(f"{d}/icon_{s}x{s}{'@2x' if m == 2 else ''}.png")
# 見え方の確認用
W = QImage(1500, 860, QImage.Format_RGB32); W.fill(QColor("#F2F2F4")); g = QPainter(W); g.fillRect(QRectF(750, 0, 750, 860), QColor("#1E1E20"))
for x in (0, 750):
    g.drawImage(x + 60, 20, full.scaled(630, 630, Qt.KeepAspectRatio, Qt.SmoothTransformation)); xx = x + 60
    for s, n in ((128, "128x128"), (64, "32x32@2x"), (32, "32x32"), (16, "16x16")):
        g.drawImage(xx, 690, QImage(f"{d}/icon_{n}.png").scaled(s, s)); xx += s + 40
    g.drawImage(xx, 690, QImage(f"{d}/icon_16x16.png").scaled(128, 128)); 
g.end(); W.save(f"{OUT}/preview.png")
