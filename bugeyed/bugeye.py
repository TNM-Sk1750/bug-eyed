"""The bug-eye look: the window's background is two domed compound eyes made of six-sided lenses.

It is only ever painted behind the text, and drawn once per window size, so it costs nothing while watching games.
"""
import math

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient
from PyQt6.QtWidgets import QWidget

# On top of the normal style: let the eyes show through, cards stay nearly solid for reading
QSS = """
QMainWindow, QWidget#page, QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }
QWidget#side { background: rgba(9, 15, 19, 120); border-right: 1px solid rgba(46, 196, 166, 70); }
QFrame#head { background: rgba(9, 15, 19, 190); border-radius: 14px; }
QFrame#card { background: rgba(17, 25, 32, 232); border: 1px solid rgba(74, 110, 118, 150); border-radius: 16px; }
QFrame#card[tone="red"] { border-color: #f05a64; }
QWidget#side QFrame#inner { background: rgba(17, 25, 32, 225); }
QWidget#side QFrame#row { background: rgba(14, 21, 27, 170); }
QWidget#side QFrame#row:hover { background: rgba(32, 46, 57, 235); }
QWidget#side QFrame#row[on="true"] { background: rgba(27, 62, 64, 240); }
"""


def _iris(angle, rho):
    """Beetle-shell colours: teal in the middle, through green and gold to violet at the rim."""
    sweep = 0.5 + 0.5 * math.sin(angle * 2 + rho * 2.6)
    hue = 168 - 60 * rho * sweep + (115 * max(0.0, rho - 0.75) * (1 - sweep) * 2.2)
    return int(hue) % 360


def draw_eye(p, rect, cell):
    """One dome of facets filling rect: big and calm in the middle, small and vivid at the rim."""
    cx, cy = rect.center().x(), rect.center().y()
    a, b = rect.width() / 2 * 1.16, rect.height() / 2 * 1.16
    glow = QRadialGradient(QPointF(cx, cy), max(a, b))
    glow.setColorAt(0, QColor("#111c22"))
    glow.setColorAt(0.6, QColor("#0c151a"))
    glow.setColorAt(1, QColor("#05090c"))
    p.fillRect(rect, glow)

    def bend(x, y):  # flat honeycomb -> dome seen from the front
        r = math.hypot(x / a, y / b)
        if r < 1e-6:
            return QPointF(cx, cy), 0.0
        k = math.sin(min(r, math.pi / 2)) / r
        return QPointF(cx + x * k, cy + y * k), r
    dx, dy = cell * math.sqrt(3), cell * 1.5
    rows, cols = int(b * math.pi / 2 / dy) + 2, int(a * math.pi / 2 / dx) + 2
    corners = [(cell * 0.93 * math.cos(math.radians(60 * i + 30)), cell * 0.93 * math.sin(math.radians(60 * i + 30))) for i in range(6)]
    for j in range(-rows, rows + 1):
        for i in range(-cols, cols + 1):
            x, y = (i + (0.5 if j % 2 else 0)) * dx, j * dy
            c, r = bend(x, y)
            if r > 1.5 or not rect.adjusted(-cell, -cell, cell, cell).contains(c):
                continue
            t = min(1.0, r / 1.25)
            col = QColor.fromHsv(_iris(math.atan2(y / b, x / a), t), 190, 215)
            poly = QPolygonF([bend(x + u, y + v)[0] for u, v in corners])
            lens = QRadialGradient(c + QPointF(-cell * 0.25, -cell * 0.3), cell * 1.15)
            hi, lo = QColor(col.lighter(135)), QColor(col.darker(260))
            hi.setAlpha(int(16 + 92 * t ** 2))
            lo.setAlpha(int(10 + 60 * t ** 2))
            lens.setColorAt(0, hi)
            lens.setColorAt(1, lo)
            edge = QColor(col)
            edge.setAlpha(int(26 + 92 * t ** 2))
            p.setBrush(lens)
            p.setPen(QPen(edge, 1))
            p.drawPolygon(poly)


class EyeRoot(QWidget):
    """The window's base. side_width() tells it where the left eye ends."""

    def __init__(self, side_width):
        super().__init__()
        self.side_width, self.on, self.pm, self.key = side_width, False, None, None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.redraw)

    def set_on(self, on):
        self.on, self.key = on, None
        self.redraw()

    def redraw(self):
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr)
        if self.on and key != self.key and self.width() > 50:
            self.key = key
            pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(QColor("#05090c"))
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            w = self.side_width()
            for r, cell in ((QRectF(0, 0, w, self.height()), 17), (QRectF(w, 0, self.width() - w, self.height()), 30)):
                p.save()
                path = QPainterPath()
                path.addRect(r)
                p.setClipPath(path)
                draw_eye(p, r, cell)
                p.restore()
            p.end()
            self.pm = pm
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.on:
            self.timer.start(60)  # once the size settles, not on every step of a drag

    def paintEvent(self, _):
        p = QPainter(self)
        if self.on and self.pm:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(self.rect(), self.pm)
        else:
            p.fillRect(self.rect(), QColor("#05090c" if self.on else "#0e1318"))
        p.setPen(Qt.PenStyle.NoPen)
