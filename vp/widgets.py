"""Videoansicht, Markierungsrahmen, Zeitleiste und Hilfs-Widgets."""
import bisect

from PySide6.QtCore import Qt, QRectF, QSizeF, QSize, Signal, QObject, QTimer, QPointF, QEvent
from PySide6.QtGui import QPen, QBrush, QColor, QPainter, QPainterPath, QFont, QValidator, QPixmap, QIcon
from PySide6.QtWidgets import (QGraphicsView, QGraphicsScene, QGraphicsRectItem, QWidget, QSizePolicy, QDoubleSpinBox,
                               QAbstractButton, QPushButton, QHBoxLayout, QLabel)
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem

from .media import fmt_time, parse_time, removed_intervals

COL_REGION = QColor(255, 152, 0)
COL_REMOVED = QColor(229, 57, 53)
COL_CROP = QColor(79, 195, 247)
COL_PLAYHEAD = QColor(106, 168, 255)
COL_KEYFRAME = QColor(255, 235, 59)
TRACK_BG, ROW_BG, LABEL, TICK, WAVE = "#16191d", "#1d2127", "#a3acb6", "#4a515c", "#5b8fd9"
SW_TEXT, SW_DIS, SW_ON, SW_OFF = "#e9ecef", "#5c636e", "#2f6fd6", "#3a414c"


class Seeker(QObject):
    """Bündelt Sprünge: der nächste Sprung startet erst, wenn das vorige Bild angezeigt wurde.
    So bleibt das Bild beim gedrückt gehaltenen Spulen sichtbar in Bewegung."""

    def __init__(self, player, sink):
        super().__init__()
        self.player, self.busy, self.pending = player, False, None
        sink.videoFrameChanged.connect(self._done)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(350)
        self.timer.timeout.connect(self._done)

    def idle(self):
        return not self.busy and self.pending is None

    def seek(self, ms):
        if self.busy:
            self.pending = ms
        else:
            self._go(ms)

    def _go(self, ms):
        self.busy, self.pending = True, None
        self.player.setPosition(int(ms))
        self.timer.start()

    def _done(self, *_):
        if not self.busy:
            return
        self.busy = False
        self.timer.stop()
        if self.pending is not None:
            self._go(self.pending)


class RegionItem(QGraphicsRectItem):
    """Rahmen einer Einblendung (verschieb-/skalierbar) oder des Zuschnitts (nur Kanten)."""

    def __init__(self, mark, bounds, on_changed, on_pressed, on_double):
        super().__init__(QRectF(*mark.rect))
        self.mark, self.bounds = mark, QRectF(bounds)
        self.is_crop = mark.kind == "crop"
        self.on_changed, self.on_pressed, self.on_double = on_changed, on_pressed, on_double
        self.margin = max(4.0, bounds.width() / 110)
        self.setAcceptHoverEvents(True)
        self.setZValue(5 if self.is_crop else 10)
        self._drag = None
        self.interactive = True
        self.set_selected(False)

    def set_interactive(self, on):
        self.interactive = on
        self.setAcceptedMouseButtons(Qt.AllButtons if on else Qt.NoButton)
        self.setAcceptHoverEvents(on)
        if not on:
            self.unsetCursor()
        self.update()

    def set_selected(self, sel):
        self.selected = sel
        base = COL_CROP if self.is_crop else COL_REGION
        pen = QPen(QColor(255, 255, 255) if sel else base, 2.5 if sel else 2)
        pen.setCosmetic(True)
        if sel:
            pen.setStyle(Qt.DashLine)
        self.setPen(pen)
        c = QColor(base)
        c.setAlpha(0 if self.is_crop else (70 if sel else 50))
        self.setBrush(QBrush(c))
        self.update()

    def boundingRect(self):
        m = self.margin
        r = self.bounds.united(self.rect()) if self.is_crop else self.rect()
        return r.adjusted(-m, -m, m, m)

    def shape(self):
        m = self.margin
        p = QPainterPath()
        p.addRect(self.rect().adjusted(-m, -m, m, m))
        if self.is_crop:
            inner = QPainterPath()
            inner.addRect(self.rect().adjusted(m, m, -m, -m))
            p = p.subtracted(inner)
        return p

    def paint(self, painter, option, widget=None):
        if not self.is_crop:
            painter.setPen(self.pen())
            painter.setBrush(self.brush())
            painter.drawRect(self.rect())
            return
        outer = QPainterPath()
        outer.addRect(self.bounds)
        inner = QPainterPath()
        inner.addRect(self.rect())
        painter.fillPath(outer.subtracted(inner), QColor(0, 0, 0, 160))
        painter.setPen(self.pen())
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(self.rect())
        if not self.interactive:
            return
        r, s = self.rect(), self.margin * 0.9
        painter.setBrush(QColor(255, 255, 255) if self.selected else COL_CROP)
        painter.setPen(Qt.NoPen)
        for pt in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight(),
                   QPointF(r.center().x(), r.top()), QPointF(r.center().x(), r.bottom()),
                   QPointF(r.left(), r.center().y()), QPointF(r.right(), r.center().y())):
            painter.drawRect(QRectF(pt.x() - s / 2, pt.y() - s / 2, s, s))

    def _edges(self, p):
        r, m, e = self.rect(), self.margin, ""
        if abs(p.y() - r.top()) < m:
            e += "t"
        elif abs(p.y() - r.bottom()) < m:
            e += "b"
        if abs(p.x() - r.left()) < m:
            e += "l"
        elif abs(p.x() - r.right()) < m:
            e += "r"
        return e

    def hoverMoveEvent(self, ev):
        e = self._edges(ev.pos())
        cur = {"t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor, "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor,
               "tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor, "tr": Qt.SizeBDiagCursor,
               "bl": Qt.SizeBDiagCursor}.get(e, Qt.ArrowCursor if self.is_crop else Qt.SizeAllCursor)
        self.setCursor(cur)

    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton:
            ev.ignore()
            return
        mode = self._edges(ev.pos()) or ("" if self.is_crop else "move")
        if not mode:
            ev.ignore()
            return
        self._drag = (mode, ev.pos(), QRectF(self.rect()))
        self.on_pressed(self.mark)
        ev.accept()

    def mouseDoubleClickEvent(self, ev):
        self.on_double(self.mark)
        ev.accept()

    def mouseMoveEvent(self, ev):
        if not self._drag:
            return
        mode, p0, r0 = self._drag
        d = ev.pos() - p0
        r = QRectF(r0)
        b = self.bounds
        if mode == "move":
            r.translate(d)
            r.translate(max(b.left() - r.left(), 0) + min(b.right() - r.right(), 0),
                        max(b.top() - r.top(), 0) + min(b.bottom() - r.bottom(), 0))
        else:
            minimum = 16 if self.is_crop else 4
            if "l" in mode:
                r.setLeft(min(max(b.left(), r0.left() + d.x()), r0.right() - minimum))
            if "r" in mode:
                r.setRight(max(min(b.right(), r0.right() + d.x()), r0.left() + minimum))
            if "t" in mode:
                r.setTop(min(max(b.top(), r0.top() + d.y()), r0.bottom() - minimum))
            if "b" in mode:
                r.setBottom(max(min(b.bottom(), r0.bottom() + d.y()), r0.top() + minimum))
        self.prepareGeometryChange()
        self.setRect(r)

    def mouseReleaseEvent(self, ev):
        if self._drag:
            self._drag = None
            r = self.rect()
            new = [r.x(), r.y(), r.width(), r.height()]
            if new != self.mark.rect:
                self.mark.rect = new
                self.on_changed("Rahmen geändert")


class VideoView(QGraphicsView):
    rect_drawn = Signal(QRectF)
    clicked = Signal()
    item_double = Signal(int)
    files_dropped = Signal(str)

    def __init__(self):
        super().__init__()
        self.scene_ = QGraphicsScene(self)
        self.setScene(self.scene_)
        self.setBackgroundBrush(QBrush(QColor(0, 0, 0)))
        self.setRenderHint(QPainter.Antialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self.video = QGraphicsVideoItem()
        self.scene_.addItem(self.video)
        self.vrect = QRectF()
        self._press = None
        self._rubber = None
        self.draw_enabled = True

    def set_video_size(self, size):
        self.video.setSize(QSizeF(size))
        self.vrect = QRectF(0, 0, size.width(), size.height())
        self.scene_.setSceneRect(self.vrect)
        self.fit()

    def fit(self):
        if not self.vrect.isEmpty():
            self.fitInView(self.vrect, Qt.KeepAspectRatio)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.fit()

    def _item_at(self, pos):
        for it in self.items(pos):
            if isinstance(it, RegionItem) and it.isVisible() and it.interactive:
                return it
        return None

    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton or self.vrect.isEmpty():
            super().mousePressEvent(ev)
            return
        if self._item_at(ev.position().toPoint()):
            super().mousePressEvent(ev)
            if ev.isAccepted() and self.scene_.mouseGrabberItem():
                return
        # Aufziehen ist auch außerhalb des Bildes möglich; das Rechteck wird auf das Bild begrenzt.
        self._press = (ev.position(), self.mapToScene(ev.position().toPoint()))

    def mouseMoveEvent(self, ev):
        if self._press is None:
            super().mouseMoveEvent(ev)
            return
        if self._rubber is None:
            if (ev.position() - self._press[0]).manhattanLength() < 5:
                return
            if not self.draw_enabled:
                self._press = (QPointF(-1e6, -1e6), self._press[1])  # kein Klick mehr, aber auch kein Rahmen
                return
            pen = QPen(QColor(255, 255, 255), 2, Qt.DashLine)
            pen.setCosmetic(True)
            self._rubber = self.scene_.addRect(QRectF(), pen, QBrush(QColor(255, 255, 255, 40)))
            self._rubber.setZValue(20)
        p = self.mapToScene(ev.position().toPoint())
        self._rubber.setRect(QRectF(self._press[1], p).normalized().intersected(self.vrect))

    def mouseReleaseEvent(self, ev):
        if self._press is None:
            super().mouseReleaseEvent(ev)
            return
        press, self._press = self._press, None
        if self._rubber is None:
            if press[0].x() > -1e5:
                self.clicked.emit()
            return
        r = self._rubber.rect()
        self.scene_.removeItem(self._rubber)
        self._rubber = None
        min_px = max(4.0, self.vrect.width() / 200)
        if r.width() >= min_px and r.height() >= min_px:
            self.rect_drawn.emit(r)

    def mouseDoubleClickEvent(self, ev):
        it = self._item_at(ev.position().toPoint())
        if it:
            self.item_double.emit(it.mark.id)
        else:
            self.mousePressEvent(ev)

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dragMoveEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        urls = [u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()]
        if urls:
            self.files_dropped.emit(urls[0])


class Timeline(QWidget):
    """Spuren-Zeitleiste: Lineal, Vorschaubilder, Einblendungen, Schnitte, Ton."""
    seek = Signal(float)
    mark_clicked = Signal(int)
    mark_double = Signal(int)
    mark_edited = Signal()
    mark_committed = Signal(str)
    view_changed = Signal()

    GUTTER, M, GRIP, LANE, LANES = 92, 10, 5, 14, 3
    RULER = 24
    ROWS = (("thumbs", "Bild", 38), ("regions", "Einblendungen", 3 * 14 + 4), ("cuts", "Schnitte", 20),
            ("wave", "Ton", 30))
    GAP = 4
    STEPS = (0.04, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)

    def __init__(self):
        super().__init__()
        self.dur, self.pos, self.marks, self.sel, self.kfs, self.fps = 0.0, 0.0, [], None, [], 25.0
        self.v0, self.vlen = 0.0, 1.0
        self.thumbs, self.wave, self.has_audio = [], None, True
        self._thumb_t = []
        self.rows, y = {}, self.RULER + 2
        for key, _label, h in self.ROWS:
            self.rows[key] = (y, h)
            y += h + self.GAP
        self.setFixedHeight(y + 2)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self._bars, self._drag, self._bg, self._bg_key = [], None, None, None
        self.zoom_buttons = []

    # ----- Daten
    def set_duration(self, d, fps):
        self.dur, self.fps = d, fps
        self.thumbs, self._thumb_t, self.wave, self.has_audio = [], [], None, True
        self._bg_key = None
        self.v0, self.vlen = -1, -1
        self.set_view(0, d)

    def add_thumb(self, t, img):
        i = bisect.bisect_left(self._thumb_t, t)
        self._thumb_t.insert(i, t)
        self.thumbs.insert(i, img)
        self._bg_key = None
        self.update()

    def set_wave(self, wave, has_audio=True):
        self.wave, self.has_audio = wave, has_audio
        self._bg_key = None
        self.update()

    # ----- Ansicht
    def min_len(self):
        return min(self.dur, max(0.2, 12 / self.fps))

    def set_view(self, v0, vlen):
        if self.dur <= 0:
            return
        vlen = max(self.min_len(), min(self.dur, vlen))
        v0 = max(0.0, min(self.dur - vlen, v0))
        if (v0, vlen) != (self.v0, self.vlen):
            self.v0, self.vlen = v0, vlen
            self.update()
            self.view_changed.emit()

    def zoom(self, factor, anchor=None):
        anchor = self.pos if anchor is None else anchor
        frac = (anchor - self.v0) / self.vlen if self.vlen else 0
        if not 0 <= frac <= 1:
            frac = 0.5
        nl = self.vlen / factor
        self.set_view(anchor - frac * nl, nl)

    def zoom_all(self):
        self.set_view(0, self.dur)

    def follow(self):
        if self.vlen < self.dur and not (self.v0 <= self.pos <= self.v0 + self.vlen):
            self.set_view(self.pos - self.vlen * 0.1, self.vlen)

    def tw(self):
        return max(1, self.width() - self.GUTTER - self.M)

    def x_of(self, t):
        return self.GUTTER + self.tw() * ((t - self.v0) / self.vlen if self.vlen > 0 else 0)

    def t_of(self, x):
        return max(0.0, min(self.dur, self.v0 + (x - self.GUTTER) / self.tw() * self.vlen))

    def row_at(self, y):
        for key, (ry, rh) in self.rows.items():
            if ry - self.GAP / 2 <= y <= ry + rh + self.GAP / 2:
                return key
        return None

    def wheelEvent(self, ev):
        if self.dur <= 0:
            return
        dx, dy = ev.angleDelta().x(), ev.angleDelta().y()
        if dx or ev.modifiers() & Qt.ShiftModifier:
            d = -(dx or dy) / 120
            self.set_view(self.v0 + d * self.vlen * 0.15, self.vlen)
        elif dy:
            self.zoom(1.3 ** (dy / 120), self.t_of(ev.position().x()))
        ev.accept()

    def add_zoom_button(self, b):
        b.setParent(self)
        self.zoom_buttons.append(b)
        x = 4
        for z in self.zoom_buttons:
            z.move(x, 1)
            x += z.width() + 2

    # ----- Zeichnen
    def _background(self):
        key = (self.v0, self.vlen, self.width(), len(self.thumbs), id(self.wave), self.has_audio)
        if self._bg is not None and key == self._bg_key:
            return self._bg
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(TRACK_BG))
        p = QPainter(pm)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        w = self.width()
        lab = QFont(self.font())
        lab.setPointSizeF(lab.pointSizeF() * 0.9)
        p.setFont(lab)
        for key_, label, _h in self.ROWS:
            y, h = self.rows[key_]
            p.setPen(QColor(LABEL))
            p.drawText(QRectF(8, y, self.GUTTER - 12, h), Qt.AlignVCenter | Qt.AlignLeft, label)
            p.fillRect(QRectF(self.GUTTER, y, w - self.GUTTER - self.M, h), QColor(ROW_BG))
        p.setClipRect(QRectF(self.GUTTER, 0, self.tw(), self.height()))
        # Vorschaubilder
        y, h = self.rows["thumbs"]
        if self.thumbs:
            img0 = self.thumbs[0]
            sw = max(8.0, img0.width() * h / max(1, img0.height()))
            x = float(self.GUTTER)
            while x < w - self.M:
                t = self.t_of(x + sw / 2)
                i = bisect.bisect_right(self._thumb_t, t) - 1
                i = max(0, min(len(self.thumbs) - 1, i))
                if i + 1 < len(self._thumb_t) and abs(self._thumb_t[i + 1] - t) < abs(self._thumb_t[i] - t):
                    i += 1
                p.drawImage(QRectF(x, y, sw - 1, h), self.thumbs[i])
                x += sw
        # Ton
        y, h = self.rows["wave"]
        mid = y + h / 2
        if self.wave:
            n = len(self.wave)
            rate = n / self.dur if self.dur else 100
            p.setPen(QPen(QColor(WAVE), 1))
            px = self.GUTTER
            while px < w - self.M:
                i0 = int(self.t_of(px) * rate)
                i1 = max(i0 + 1, int(self.t_of(px + 1) * rate))
                if i0 < n:
                    v = max(self.wave[i0:min(n, i1)])
                    a = max(0.5, v * (h / 2 - 2))
                    p.drawLine(QPointF(px + 0.5, mid - a), QPointF(px + 0.5, mid + a))
                px += 1
        elif not self.has_audio:
            p.setPen(QColor(LABEL))
            p.drawText(QRectF(self.GUTTER + 6, y, 300, h), Qt.AlignVCenter, "Keine Tonspur")
        # Lineal
        f = QFont(self.font())
        f.setPointSizeF(f.pointSizeF() * 0.85)
        p.setFont(f)
        pxps = self.tw() / self.vlen
        step = next((s for s in self.STEPS if s * pxps >= 80), 3600)
        minor = step / 5
        t = int(self.v0 / minor) * minor
        while t <= self.v0 + self.vlen + minor:
            x = self.x_of(t)
            major = abs(round(t / step) * step - t) < minor / 10
            p.setPen(QColor(LABEL if major else TICK))
            p.drawLine(QPointF(x, self.RULER - (9 if major else 4)), QPointF(x, self.RULER))
            if major:
                p.drawText(QPointF(x + 3, 13), fmt_time(t, ms=step < 0.1) if step < 1 else fmt_time(t).split(".")[0])
            t += minor
        p.end()
        self._bg, self._bg_key = pm, key
        return pm

    def paintEvent(self, ev):
        p = QPainter(self)
        if self.dur <= 0:
            p.fillRect(self.rect(), QColor(TRACK_BG))
            return
        p.drawPixmap(0, 0, self._background())
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        p.setClipRect(QRectF(self.GUTTER - 6, 0, self.tw() + 12, h))
        # Keyframes
        i0 = bisect.bisect_left(self.kfs, self.v0)
        i1 = bisect.bisect_right(self.kfs, self.v0 + self.vlen)
        if 0 < i1 - i0 < self.tw() / 4:
            p.setPen(QPen(COL_KEYFRAME, 1))
            for k in self.kfs[i0:i1]:
                x = self.x_of(k)
                p.drawLine(QPointF(x, self.RULER - 5), QPointF(x, self.RULER))
        # Entfernte Bereiche: über allen Spuren abdunkeln, in der Schnitt-Spur gestreift
        top = self.rows["thumbs"][0]
        cy, ch = self.rows["cuts"]
        shade = QColor(COL_REMOVED)
        shade.setAlpha(70)
        fill = QColor(COL_REMOVED)
        fill.setAlpha(150)
        stripe = QBrush(QColor(255, 255, 255, 60), Qt.BDiagPattern)
        for s, e in removed_intervals(self.marks, self.dur):
            r = QRectF(self.x_of(s), top, max(2, self.x_of(e) - self.x_of(s)), h - top - 2)
            p.fillRect(r, shade)
            rc = QRectF(r.x(), cy, r.width(), ch)
            p.fillRect(rc, fill)
            p.fillRect(rc, stripe)
        for m in self.marks:
            if m.kind == "cut" and m.end is None:
                x = self.x_of(m.start)
                p.setPen(QPen(COL_REMOVED, 2, Qt.DashLine))
                p.drawLine(QPointF(x, cy + ch / 2), QPointF(max(x, self.x_of(self.pos)), cy + ch / 2))
                p.drawLine(QPointF(x, cy), QPointF(x, cy + ch))
        # Einblendungen
        self._bars = []
        ry, _rh = self.rows["regions"]
        lanes_end = [-1.0] * self.LANES
        for m in sorted((m for m in self.marks if m.kind == "region"), key=lambda m: m.start):
            end = m.end if m.end is not None else max(self.pos, m.start + 0.5)
            lane = next((i for i, le in enumerate(lanes_end) if le < m.start), self.LANES - 1)
            lanes_end[lane] = end
            r = QRectF(self.x_of(m.start), ry + 2 + lane * self.LANE,
                       max(4, self.x_of(end) - self.x_of(m.start)), self.LANE - 3)
            pen = QPen(QColor(255, 255, 255) if m.id == self.sel else COL_REGION.darker(150),
                       2 if m.id == self.sel else 1)
            if m.end is None:
                pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.setBrush(COL_REGION)
            p.drawRoundedRect(r, 3, 3)
            self._bars.append((r, m))
        for m in self.marks:
            if m.kind in ("cut", "intro", "outro") and m.id == self.sel:
                e = m.end if m.end is not None else (self.dur if m.kind == "outro" else self.pos)
                p.setPen(QPen(QColor(255, 255, 255), 2))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(self.x_of(m.start), cy - 1, self.x_of(e) - self.x_of(m.start), ch + 2), 3, 3)
        x = self.x_of(self.pos)
        p.setPen(QPen(COL_PLAYHEAD, 2))
        p.drawLine(QPointF(x, self.RULER - 4), QPointF(x, h))
        p.setBrush(COL_PLAYHEAD)
        p.setPen(Qt.NoPen)
        p.drawPolygon([QPointF(x - 5, self.RULER - 10), QPointF(x + 5, self.RULER - 10), QPointF(x, self.RULER - 3)])

    # ----- Maus
    def _edges_of(self, m):
        if m.kind == "intro":
            return [("end", m.end)]
        if m.kind == "outro":
            return [("start", m.start)]
        return [("start", m.start), ("end", m.end)]

    def _edge_at(self, pt):
        for r, m in self._bars:
            if r.top() - 2 <= pt.y() <= r.bottom() + 2:
                for which, t in self._edges_of(m):
                    if t is not None and abs(self.x_of(t) - pt.x()) <= self.GRIP:
                        return m, which
        if pt.y() > self.RULER and self.row_at(pt.y()) != "regions":
            for m in self.marks:
                if m.kind in ("cut", "intro", "outro"):
                    for which, t in self._edges_of(m):
                        if t is not None and abs(self.x_of(t) - pt.x()) <= self.GRIP:
                            return m, which
        return None

    def _bar_at(self, pt):
        return next((m for r, m in self._bars if r.contains(pt)), None)

    def _removed_at(self, pt):
        if pt.y() <= self.RULER:
            return None
        t = self.t_of(pt.x())
        for m in self.marks:
            if m.kind in ("cut", "intro", "outro"):
                e = m.end if m.end is not None else (self.dur if m.kind == "outro" else self.pos)
                if min(m.start, e) <= t <= max(m.start, e):
                    return m
        return None

    def mousePressEvent(self, ev):
        if self.dur <= 0 or ev.button() != Qt.LeftButton or ev.position().x() < self.GUTTER - 4:
            return
        pt = ev.position()
        e = self._edge_at(pt)
        if e:
            self._drag = ("edge", e[0], e[1], getattr(e[0], e[1]))
            self.mark_clicked.emit(e[0].id)
            return
        m = self._bar_at(pt)
        if m is None and self.row_at(pt.y()) == "cuts":
            m = self._removed_at(pt)
        if m:
            self._drag = None
            self.mark_clicked.emit(m.id)
            return
        self._drag = ("scrub",)
        self.seek.emit(self.t_of(pt.x()))

    def mouseMoveEvent(self, ev):
        pt = ev.position()
        if not ev.buttons() & Qt.LeftButton or not self._drag:
            if pt.x() < self.GUTTER - 4:
                self.unsetCursor()
            elif self._edge_at(pt):
                self.setCursor(Qt.SizeHorCursor)
            elif self._bar_at(pt) or (self.row_at(pt.y()) == "cuts" and self._removed_at(pt)):
                self.setCursor(Qt.PointingHandCursor)
            else:
                self.setCursor(Qt.IBeamCursor)
            return
        if self._drag[0] == "scrub":
            self.seek.emit(self.t_of(pt.x()))
            return
        _, m, which, _orig = self._drag
        t = self.t_of(pt.x())
        if abs(self.x_of(self.pos) - pt.x()) < 6:
            t = self.pos
        if which == "start":
            hi = (m.end if m.end is not None else self.dur) - 0.04
            m.start = max(0.0, min(t, hi))
        else:
            m.end = min(self.dur, max(t, m.start + 0.04))
        self.update()
        self.mark_edited.emit()

    def mouseReleaseEvent(self, ev):
        if self._drag and self._drag[0] == "edge":
            _, m, which, orig = self._drag
            if getattr(m, which) != orig:
                self.mark_committed.emit("Zeit verschoben")
        self._drag = None

    def mouseDoubleClickEvent(self, ev):
        m = self._bar_at(ev.position()) or self._removed_at(ev.position())
        if m:
            self.mark_double.emit(m.id)


class Switch(QAbstractButton):
    """Beschrifteter Schiebeschalter."""

    def __init__(self, text):
        super().__init__()
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMinimumHeight(28)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 56, 28)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on, en = self.isChecked(), self.isEnabled()
        p.setPen(QColor(SW_TEXT if en else SW_DIS))
        p.drawText(self.rect().adjusted(0, 0, -48, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        tr = QRectF(self.width() - 38, self.height() / 2 - 10, 36, 20)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(SW_ON if on and en else SW_OFF))
        p.drawRoundedRect(tr, 10, 10)
        p.setBrush(QColor("#ffffff") if en else QColor(SW_DIS))
        kx = tr.right() - 18 if on else tr.left() + 2
        p.drawEllipse(QRectF(kx, tr.top() + 2, 16, 16))


class KeyButton(QPushButton):
    """Schaltfläche mit optionalem Icon, Text und Tastenkürzel-Kästchen."""

    def __init__(self, text, key=None, icon=None):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 8 if key else 12, 0)
        lay.setSpacing(8)
        self.icon_lbl, self._icon = None, icon
        if icon is not None:
            self.icon_lbl = QLabel()
            self.icon_lbl.setPixmap(icon.pixmap(16, 16))
            lay.addWidget(self.icon_lbl)
        self.text_lbl = QLabel(text)
        lay.addWidget(self.text_lbl)
        self.key_lbl = None
        if key:
            self.key_lbl = QLabel(key)
            self.key_lbl.setObjectName("kbd")
            lay.addWidget(self.key_lbl)
        lay.insertStretch(0)
        lay.addStretch()
        for w in (self.icon_lbl, self.text_lbl, self.key_lbl):
            if w:
                w.setAttribute(Qt.WA_TransparentForMouseEvents)
                w.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMinimumHeight(32)

    def set_text(self, text):
        self.text_lbl.setText(text)
        self.updateGeometry()

    def changeEvent(self, ev):
        if ev.type() == QEvent.EnabledChange and self.icon_lbl:
            mode = QIcon.Normal if self.isEnabled() else QIcon.Disabled
            self.icon_lbl.setPixmap(self._icon.pixmap(16, 16, mode))
        super().changeEvent(ev)

    def sizeHint(self):
        h = self.layout().sizeHint()
        return QSize(h.width(), max(32, h.height()))

    def minimumSizeHint(self):
        return self.sizeHint()

class TimeSpin(QDoubleSpinBox):
    """Zeitfeld im Format m:ss.mmm; Pfeiltasten springen bildweise."""

    def __init__(self, dur, fps):
        super().__init__()
        self.setDecimals(3)
        self.setRange(0.0, dur)
        self.setSingleStep(1.0 / fps)
        self.setAccelerated(True)

    def textFromValue(self, v):
        return fmt_time(v, ms=True)

    def valueFromText(self, text):
        v = parse_time(text)
        return self.value() if v is None else v

    def validate(self, text, pos):
        v = parse_time(text)
        ok = v is not None and self.minimum() <= v <= self.maximum()
        return (QValidator.Acceptable if ok else QValidator.Intermediate), text, pos

    def fixup(self, text):
        return self.textFromValue(self.value())
