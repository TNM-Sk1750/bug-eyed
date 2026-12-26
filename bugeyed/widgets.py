"""Building blocks for Bug-Eyed's native (Qt) window: colours, cards, charts, fold-outs."""
import os

from PyQt6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap, QTextBlockFormat, QTextCursor, QTextDocument
from PyQt6.QtWidgets import (QAbstractSpinBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                             QSizePolicy, QTextEdit, QVBoxLayout, QWidget)

from . import netwatch, plain
from .util import RES

BG, PANEL, PANEL2, LINE = "#0e1318", "#161e26", "#1c2630", "#2a3642"
TEXT, MUTED, FAINT = "#e8eef4", "#95a3b2", "#6b7886"
TEAL, BLUE, RED, ORANGE, GREEN, YELLOW, PURPLE = "#2ec4a6", "#5b9bff", "#f05a64", "#f2a43c", "#45c46a", "#e6c84a", "#c08cff"
COLORS = {"red": RED, "orange": ORANGE, "green": GREEN, "blue": BLUE, "grey": MUTED, "teal": TEAL, "yellow": YELLOW}

_CHECK = os.path.join(RES, "static", "icons", "check.png").replace("\\", "/")
_ARROW = os.path.join(RES, "static", "icons", "arrow.png").replace("\\", "/")

QSS = f"""
* {{ font-family: 'Segoe UI'; font-size: 14px; color: {TEXT}; }}
QMainWindow, QWidget#page, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {BG}; }}
QScrollArea {{ border: none; }}
QLabel {{ background: transparent; }}
QWidget#side {{ background: {PANEL}; border-right: 1px solid {LINE}; }}
QFrame#card {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 12px; }}
QFrame#card[tone="red"] {{ border-color: {RED}; }}
QFrame#inner {{ background: {PANEL2}; border: 1px solid {LINE}; border-radius: 10px; }}
QFrame#inner[tone="yellow"] {{ background: #25261c; border-color: #6e632c; }}
QFrame#inner[tone="blue"] {{ background: #16222f; border-color: #2c4a72; }}
QFrame#inner[tone="red"] {{ background: #2c1a20; border-color: #7d343c; }}
QFrame#inner[tone="orange"] {{ background: #2b2419; border-color: #7a572a; }}
QFrame#row {{ background: transparent; border: none; border-radius: 8px; }}
QFrame#row:hover {{ background: {PANEL2}; }}
QFrame#row[on="true"] {{ background: #223040; }}
QFrame#opt {{ background: transparent; border: 1px solid {LINE}; border-radius: 10px; }}
QFrame#opt:hover {{ border-color: #4a5a6a; }}
QFrame#opt[on="true"] {{ border-color: {TEAL}; background: #162a2b; }}
QPushButton {{ background: {PANEL2}; border: 1px solid {LINE}; border-radius: 8px; padding: 9px 16px; }}
QPushButton:hover {{ border-color: #4a5a6a; }}
QPushButton:pressed {{ background: #24303c; }}
QPushButton:focus {{ border-color: {BLUE}; }}
QPushButton:disabled {{ color: {FAINT}; }}
QPushButton[kind="primary"] {{ background: #1f7a68; border-color: #2a927d; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: #258f7a; }}
QPushButton[kind="primary"]:disabled {{ background: #1b3d38; border-color: #1b3d38; color: {MUTED}; }}
QPushButton[kind="link"] {{ background: transparent; border: none; color: {BLUE}; padding: 2px 4px; text-align: left; }}
QPushButton[kind="link"]:hover {{ text-decoration: underline; }}
QPushButton[kind="fold"] {{ background: transparent; border: none; font-size: 16px; font-weight: 600; text-align: left; padding: 4px 0; }}
QLineEdit, QTextEdit#edit, QSpinBox, QComboBox {{ background: #0b1015; border: 1px solid {LINE}; border-radius: 8px;
  padding: 8px 10px; selection-background-color: #2b5f8f; }}
QLineEdit:focus, QTextEdit#edit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {BLUE}; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox::down-arrow {{ image: url("{_ARROW}"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {PANEL2}; border: 1px solid {LINE}; selection-background-color: #2b4a5f; outline: none; }}
QTextEdit#mono, QTextEdit#edit[mono="true"] {{ font-family: 'Cascadia Mono', Consolas; font-size: 13px; }}
QTextEdit#mono {{ background: #0b1015; border: 1px solid {LINE}; border-radius: 8px; padding: 8px; }}
QTextEdit#flow {{ background: transparent; border: none; }}
QCheckBox {{ spacing: 10px; }}
QCheckBox::indicator {{ width: 20px; height: 20px; border: 1px solid #4a5a6a; border-radius: 5px; background: #0b1015; }}
QCheckBox::indicator:checked {{ background: {TEAL}; border-color: {TEAL}; image: url("{_CHECK}"); }}
QRadioButton::indicator {{ width: 16px; height: 16px; border: 2px solid #4a5a6a; border-radius: 10px; background: #0b1015; }}
QRadioButton::indicator:checked {{ border: 5px solid {TEAL}; width: 10px; height: 10px; background: #ffffff; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #33414f; border-radius: 5px; min-height: 40px; margin: 2px; }}
QScrollBar::handle:vertical:hover {{ background: #47586a; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; }}
QScrollBar::handle:horizontal {{ background: #33414f; border-radius: 5px; min-width: 40px; margin: 2px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QToolTip {{ background: #26323e; color: {TEXT}; border: 1px solid #4a5a6a; padding: 8px; }}
QMessageBox, QDialog {{ background: {PANEL}; }}
"""


# ---------------------------------------------------------------- background work
class _Relay(QObject):
    done = pyqtSignal(object)


_relays = set()


def background(work, then, owner=None):
    """Run work() off the window's thread, then then(result, error) on it. Skipped if owner is gone."""
    relay = _Relay()
    _relays.add(relay)

    def finish(r):
        _relays.discard(relay)
        if owner is not None:
            try:
                owner.objectName()
            except RuntimeError:  # the page was closed meanwhile
                return
        then(*r)
    relay.done.connect(finish)

    def go():
        try:
            r = (work(), None)
        except Exception as e:
            r = (None, e)
        relay.done.emit(r)
    QThreadPool.globalInstance().start(go)


# ---------------------------------------------------------------- small pieces
def label(text="", size=None, color=None, bold=False, wrap=True, select=False):
    l = QLabel()
    l.setTextFormat(Qt.TextFormat.PlainText)  # log text can contain anything; never treat it as markup
    l.setText(str(text))
    l.setWordWrap(wrap)
    css = ("font-size:%dpx;" % size if size else "") + ("color:%s;" % color if color else "") + ("font-weight:600;" if bold else "")
    if css:
        l.setStyleSheet(css)
    if select:
        l.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return l


def tip(key):
    l = QLabel("?")
    l.setFixedSize(19, 19)
    l.setAlignment(Qt.AlignmentFlag.AlignCenter)
    l.setStyleSheet("background:#2a3642;border-radius:9px;font-size:12px;font-weight:600;color:#b9c6d3;")
    l.setToolTip("<div style='width:300px'>%s</div>" % plain.TIPS.get(key, key))
    l.setCursor(Qt.CursorShape.WhatsThisCursor)
    return l


def badge(text, color="grey"):
    c = COLORS.get(color, color)
    q = QColor(c)
    l = QLabel(text)
    l.setTextFormat(Qt.TextFormat.PlainText)
    l.setStyleSheet("color:%s;background:rgba(%d,%d,%d,40);border:1px solid rgba(%d,%d,%d,130);border-radius:11px;"
                    "padding:2px 10px;font-size:13px;font-weight:600;" % ((c,) + (q.red(), q.green(), q.blue()) * 2))
    l.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return l


def kind_badge(kind):
    return badge(*plain.KINDS.get(kind, plain.KINDS["unknown"]))


def button(text, fn=None, kind=None):
    b = QPushButton(text)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    if kind:
        b.setProperty("kind", kind)
    if fn:
        b.clicked.connect(lambda: fn())
    return b


def hbox(*items, spacing=10, stretch=True):
    h = QHBoxLayout()
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(spacing)
    for i in items:
        if i is None:
            h.addStretch(1)
        elif isinstance(i, QWidget):
            h.addWidget(i)
        else:
            h.addLayout(i)
    if stretch and None not in items:
        h.addStretch(1)
    return h


def heading(text, tip_key=None, size=19, right=None):
    l = label(text, size, bold=True, wrap=False)
    return hbox(l, *([tip(tip_key)] if tip_key else []), None, *(right or []), spacing=8)


def clear(layout):
    while layout.count():
        it = layout.takeAt(0)
        if it.widget():
            it.widget().hide()
            it.widget().deleteLater()
        elif it.layout():
            clear(it.layout())


class Box(QFrame):
    """A card (or an inner panel)."""

    def __init__(self, title=None, tip_key=None, right=None, name="card", tone=None, pad=20, spacing=10):
        super().__init__()
        self.setObjectName(name)
        if tone:
            self.setProperty("tone", tone)
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(pad, pad - 4, pad, pad - 2)
        self.v.setSpacing(spacing)
        if title:
            self.v.addLayout(heading(title, tip_key, right=right))

    def add(self, *items):
        for i in items:
            if isinstance(i, QWidget):
                self.v.addWidget(i)
            else:
                self.v.addLayout(i)
        return self


def banner(text, tone="blue", right=None):
    b = Box(name="inner", tone=tone, pad=14)
    h = QHBoxLayout()
    h.addWidget(label(text), 1)
    if right:
        h.addWidget(right)
    return b.add(h)


class Row(QFrame):
    clicked = pyqtSignal()

    def __init__(self, name="row"):
        super().__init__()
        self.setObjectName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.h = QHBoxLayout(self)
        self.h.setContentsMargins(12, 9, 12, 9)
        self.h.setSpacing(12)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(e)


class Elide(QLabel):
    """One line that ends in ... when there isn't room."""

    def __init__(self, text, color=MUTED):
        super().__init__()
        self.full = " ".join(str(text or "").split())
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setStyleSheet("color:%s;" % color)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)

    def resizeEvent(self, e):
        self.setText(QFontMetrics(self.font()).elidedText(self.full, Qt.TextElideMode.ElideRight, self.width()))
        super().resizeEvent(e)


class Flow(QTextEdit):
    """Read-only text that is exactly as tall as it needs to be."""

    def __init__(self, markdown=None, name="flow", text=None, max_height=None):
        super().__init__()
        self.setObjectName(name)
        self.setReadOnly(True)
        self.max_height = max_height
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if max_height else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        if markdown is not None:
            f = QFont("Segoe UI")
            f.setPixelSize(15)
            self.document().setDefaultFont(f)
            # no HTML, and pictures are dropped so a report can never load anything
            self.document().setMarkdown(markdown.replace("![", "["), QTextDocument.MarkdownFeature.MarkdownNoHTML)
            self._breathe()
        else:
            self.setPlainText(text or "")
        self.fit()

    def _breathe(self):
        """Comfortable spacing: Qt's own markdown layout is very tight."""
        b, first = self.document().begin(), True
        while b.isValid():
            c, f = QTextCursor(b), b.blockFormat()
            item = b.textList() is not None
            f.setLineHeight(125, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            f.setTopMargin(0 if first else 3 if item else 13)
            f.setBottomMargin(2)
            c.setBlockFormat(f)
            first, b = False, b.next()

    def loadResource(self, kind, url):
        return None

    def fit(self):
        self.document().setTextWidth(max(50, self.viewport().width()))
        pad = 24 if self.objectName() == "mono" else 4
        h = int(self.document().size().height()) + pad
        self.setFixedHeight(min(h, self.max_height) if self.max_height else h)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def wheelEvent(self, e):
        bar = self.verticalScrollBar()
        if self.max_height and bar.maximum() > 0 and self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()  # let the page scroll


class Edit(QTextEdit):
    def __init__(self, text="", placeholder="", rows=4, mono=False):
        super().__init__()
        self.setObjectName("edit")
        self.setAcceptRichText(False)
        self.setProperty("mono", mono)
        self.setPlainText(text or "")
        self.setPlaceholderText(placeholder)
        self.setTabChangesFocus(True)
        self.setFixedHeight(rows * 20 + 24)

    def wheelEvent(self, e):
        if self.hasFocus() and self.verticalScrollBar().maximum() > 0:
            super().wheelEvent(e)
        else:
            e.ignore()


class NoWheel(QObject):
    """Scrolling the page must not change a number or a list choice by accident."""

    def eventFilter(self, o, e):
        if e.type() == QEvent.Type.Wheel and isinstance(o, (QComboBox, QAbstractSpinBox)):
            e.ignore()
            return True
        return False


class Fold(Box):
    """A section that opens when clicked; its contents are only built then."""

    def __init__(self, title, build, opened=False):
        super().__init__(pad=16, spacing=8)
        self.title, self.build, self.body = title, build, None
        self.btn = button("", self.toggle, "fold")
        self.btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)  # a long title never widens the page
        self.open_ = False
        self.fit = QTimer(self)
        self.fit.setSingleShot(True)
        self.fit.timeout.connect(lambda: self._name(self.open_))
        self.v.addWidget(self.btn)
        self._name(False)
        if opened:
            self.toggle()

    def _name(self, on):
        self.open_ = on
        text = ("▾  " if on else "▸  ") + self.title
        self.btn.setText(QFontMetrics(self.btn.font()).elidedText(text, Qt.TextElideMode.ElideRight, max(200, self.btn.width() - 8)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit.start()

    def toggle(self):
        if self.body is None:
            self.body = QWidget()
            v = QVBoxLayout(self.body)
            v.setContentsMargins(0, 4, 0, 4)
            v.setSpacing(10)
            self.build(v)
            self.v.addWidget(self.body)
            self._name(True)
        else:
            on = self.body.isHidden()
            self.body.setVisible(on)
            self._name(on)


def stat(title, value, tip_key=None, color=None, sub=None, boxed=True):
    b = Box(name="card" if boxed else "plain", pad=16 if boxed else 4, spacing=3)
    v = label(value, 20 if len(str(value)) < 22 else 14, color, bold=True)
    b.add(hbox(label(title, 13, MUTED, wrap=False), *([tip(tip_key)] if tip_key else []), spacing=7), v)
    if sub:
        b.add(label(sub, 13, MUTED))
    b.v.addStretch(1)
    b.value = v
    return b


def grid(items, cols):
    g = QGridLayout()
    g.setContentsMargins(0, 0, 0, 0)
    g.setSpacing(14)
    for i, w in enumerate(items):
        g.addWidget(w, i // cols, i % cols)
    for c in range(cols):
        g.setColumnStretch(c, 1)
    return g


def table(rows):
    g = QGridLayout()
    g.setHorizontalSpacing(18)
    g.setVerticalSpacing(6)
    g.setColumnStretch(1, 1)
    for i, (k, v) in enumerate(r for r in rows if r[1]):
        g.addWidget(label(k, color=MUTED, wrap=False), i, 0, Qt.AlignmentFlag.AlignTop)
        g.addWidget(label(v, select=True), i, 1)
    return g


def eye(size=44):
    l = QLabel()
    pm = QPixmap(os.path.join(RES, "static", "icons", "eye.png"))
    dpr = 2
    pm = pm.scaled(size * dpr, size * dpr, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    pm.setDevicePixelRatio(dpr)
    l.setPixmap(pm)
    l.setFixedSize(size, size)
    return l


# ---------------------------------------------------------------- charts
class Chart(QWidget):
    """Lines over minutes. series: [(name, colour, [(minute, value or None)], filled)]"""

    def __init__(self, unit="mb", height=240):
        super().__init__()
        self.unit, self.series, self.hover = unit, [], None
        self.setFixedHeight(height)
        self.setMouseTracking(True)

    def set(self, series):
        self.series = series
        self.update()

    def _fmt(self, v):
        return plain.mb(v) if self.unit == "mb" else plain.pct(v) if self.unit == "pct" else "no answer" if v >= netwatch.LOST else "%d ms" % v

    def _scale(self):
        vals = [v for s in self.series for _, v in s[2] if v is not None]
        top = max(vals or [0])
        if self.unit == "ms":
            step = next(s for s in (20, 50, 100, 200, 250) if top / s <= 5 or s == 250)
            return float(max(100, min(1000, step * -(-top // step)))), float(step)
        if self.unit != "mb":
            return 100.0 if top <= 100 else top * 1.05, 25.0
        for step in (256, 512, 1024, 2048, 2560, 4096, 5120, 8192, 10240, 20480):
            if top / step <= 5:
                break
        return step * (int(top / step) + 1), step

    def _area(self):
        return QRectF(64, 10, max(10, self.width() - 80), self.height() - 40)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        a = self._area()
        xs = [x for s in self.series for x, _ in s[2]]
        span = max(1.0, max(xs or [0]))
        top, step = self._scale()
        f = QFont("Segoe UI")
        f.setPixelSize(12)
        p.setFont(f)

        def pt(x, v):
            return QPointF(a.left() + x / span * a.width(), a.bottom() - min(v, top) / top * a.height())
        v = 0.0
        while v <= top + 0.01:
            y = pt(0, v).y()
            p.setPen(QPen(QColor(LINE), 1))
            p.drawLine(QPointF(a.left(), y), QPointF(a.right(), y))
            p.setPen(QColor(FAINT))
            p.drawText(QRectF(0, y - 9, 56, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._fmt(v) if v else "0")
            v += step
        xstep = next((s for s in (0.5, 1, 2, 5, 10, 15, 30, 60, 120) if span / s <= 7), 240)
        x = 0.0
        while x <= span + 0.001:
            p.drawText(QRectF(pt(x, 0).x() - 35, a.bottom() + 8, 70, 18), Qt.AlignmentFlag.AlignCenter, "%g min" % x)
            x += xstep
        if not xs:
            p.setPen(QColor(MUTED))
            p.drawText(a, Qt.AlignmentFlag.AlignCenter, "No readings yet")
            return
        for _, color, pts, filled in self.series:
            path, start, last = QPainterPath(), None, None
            for x, v in pts:
                if v is None:
                    continue
                q = pt(x, v)
                if start is None:
                    path.moveTo(q)
                    start = q
                else:
                    path.lineTo(q)
                last = q
            if start is None:
                continue
            if filled:
                area = QPainterPath(path)
                area.lineTo(last.x(), a.bottom())
                area.lineTo(start.x(), a.bottom())
                area.closeSubpath()
                c = QColor(color)
                c.setAlpha(26)
                p.fillPath(area, c)
            p.setPen(QPen(QColor(color), 2))
            p.drawPath(path)
        if self.hover is not None and a.left() <= self.hover <= a.right():
            m = (self.hover - a.left()) / a.width() * span
            lines = []
            for name, color, pts, _ in self.series:
                near = min((q for q in pts if q[1] is not None), key=lambda q: abs(q[0] - m), default=None)
                if near:
                    lines.append((color, "%s  %s" % (name, self._fmt(near[1]))))
                    p.setBrush(QColor(color))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawEllipse(pt(*near), 4, 4)
            p.setPen(QPen(QColor("#5a6b7c"), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(self.hover, a.top()), QPointF(self.hover, a.bottom()))
            w, h = 170, 24 + 18 * len(lines)
            bx = self.hover + 12 if self.hover + 12 + w < self.width() else self.hover - 12 - w
            box = QRectF(bx, a.top() + 4, w, h)
            p.setPen(QPen(QColor("#4a5a6a"), 1))
            p.setBrush(QColor("#26323e"))
            p.drawRoundedRect(box, 7, 7)
            p.setPen(QColor(MUTED))
            p.drawText(box.adjusted(10, 4, 0, 0), "%.1f min in" % m)
            for i, (color, text) in enumerate(lines):
                p.setPen(QColor(color))
                p.drawText(box.adjusted(10, 22 + 18 * i, 0, 0), text)

    def mouseMoveEvent(self, e):
        self.hover = e.position().x()
        self.update()

    def leaveEvent(self, _):
        self.hover = None
        self.update()


def legend(*items):
    return hbox(*[label("●  " + t, 13, c, wrap=False) for t, c in items], spacing=18)


def mem_card(title, height=240):
    b, c = Box(title, "leak"), Chart("mb", height)
    b.add(c, legend(("RAM used by the game", TEAL), ("Video memory (VRAM)", BLUE)))
    b.chart = c
    return b


def busy_card(title, height=240):
    b, c = Box(title, "cpu"), Chart("pct", height)
    b.add(c, legend(("Graphics card (GPU)", ORANGE), ("Processor (CPU)", PURPLE)))
    b.chart = c
    return b


def fill_charts(mem, busy, samples, keys=("ram", "vram", "gpu", "cpu")):
    t0 = samples[0].get("t") or 0 if samples else 0
    s = [[(((x.get("t") or t0) - t0) / 60, x.get(k)) for x in samples] for k in keys]
    mem.chart.set([("RAM", TEAL, s[0], True), ("VRAM", BLUE, s[1], True)])
    busy.chart.set([("GPU", ORANGE, s[2], False), ("CPU", PURPLE, s[3], False)])


def net_card(title, text=None):
    b, c = Box(title), Chart("ms")
    b.add(label(text or "How long a tiny message takes to get an answer, every second. Lower is better; a tall spike is lag.", color=MUTED if not text else None))
    b.add(c, legend(("Internet", BLUE), ("Your router", ORANGE)))
    b.chart = c
    return b


def fill_net(card, rows):
    t0 = rows[0]["t"] if rows else 0
    card.chart.set([(name, color, [((r["t"] - t0) / 60, r[k]) for r in rows], False)
                    for name, color, k in (("Internet", BLUE, "internet_ms"), ("Router", ORANGE, "router_ms"))])


class Toast(QLabel):
    def __init__(self, parent):
        super().__init__(parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def say(self, text, bad=False):
        self.setText(text)
        self.setStyleSheet("background:%s;border:1px solid %s;border-radius:10px;padding:12px 18px;" % (
            ("#3a1e24", RED) if bad else ("#1d332f", TEAL)))
        w = min(620, self.parent().width() - 60)
        self.setFixedWidth(w)
        self.adjustSize()
        self.move((self.parent().width() - w) // 2, self.parent().height() - self.height() - 28)
        self.raise_()
        self.show()
        self.timer.start(7000 if bad else 3800)
