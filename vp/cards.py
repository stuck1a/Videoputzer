"""Markierungskarten der Seitenleiste."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton, QToolButton, QLineEdit, QButtonGroup, QWidget,
)

from . import theme
from .media import KIND_LABEL, fmt_time
from .widgets import TimeSpin, KeyButton

CHIP = {"region": "#ff9800", "cut": "#e53935", "intro": "#e53935", "outro": "#e53935", "crop": "#4fc3f7"}


def default_name(m, marks):
    if m.kind in ("region", "cut"):
        n = sum(1 for o in marks if o.kind == m.kind and o.id <= m.id)
        return f"{'Einblendung' if m.kind == 'region' else 'Stück'} {n}"
    return KIND_LABEL[m.kind]


def display_name(m, marks):
    return m.name or default_name(m, marks)


def range_text(m, now, scale):
    if m.kind == "crop":
        if not m.rect:
            return ""
        sx, sy = scale
        x, y, w, h = m.rect
        return f"{round(w * sx)}×{round(h * sy)} ab {round(x * sx)}, {round(y * sy)}"
    if m.kind == "outro":
        return f"{fmt_time(m.start)} – Schluss"
    if m.end is None:
        return f"{fmt_time(m.start)} – offen"
    return f"{fmt_time(m.start)} – {fmt_time(m.end)}"


def _icon_button(name, tip, fn, color=theme.TEXT):
    b = QToolButton()
    b.setIcon(theme.icon(name, color, 16))
    b.setToolTip(tip)
    b.setFixedSize(30, 30)
    b.setFocusPolicy(Qt.NoFocus)
    b.clicked.connect(fn)
    return b


class ClickRow(QWidget):
    def __init__(self, on_click, on_double):
        super().__init__()
        self.on_click, self.on_double = on_click, on_double
        self.setAttribute(Qt.WA_StyledBackground)
        self.setAttribute(Qt.WA_Hover)
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.on_click()

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.on_double()


class MarkCard(QFrame):
    """ctx stellt bereit: marks, info, scale(), now(), select(id), commit(label), changed(), seek(t),
    preview(), detect(), reset_crop(), edit(id), delete(id), set_method(m, key)."""

    def __init__(self, mark, ctx):
        super().__init__()
        self.m, self.ctx, self._busy = mark, ctx, False
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)

        head = ClickRow(lambda: ctx.select(mark.id), lambda: ctx.edit(mark.id))
        head.setObjectName("cardhead")
        head.setToolTip("Klick: auf-/zuklappen · Doppelklick: genaue Werte")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(10, 8, 10, 8)
        hl.setSpacing(10)
        chip = QLabel()
        chip.setFixedSize(10, 10)
        chip.setStyleSheet(f"background: {CHIP[mark.kind]}; border-radius: 3px;")
        hl.addWidget(chip)
        col = QVBoxLayout()
        col.setSpacing(1)
        self.lbl_name = QLabel()
        self.lbl_name.setStyleSheet("font-weight: 600;")
        self.lbl_range = QLabel()
        self.lbl_range.setObjectName("muted")
        self.lbl_range.setStyleSheet("font-family: Consolas; font-size: 8.5pt;")
        col.addWidget(self.lbl_name)
        col.addWidget(self.lbl_range)
        hl.addLayout(col, 1)
        self.lbl_kind = QLabel(KIND_LABEL[mark.kind])
        self.lbl_kind.setObjectName("muted")
        self.lbl_kind.setStyleSheet("font-size: 8.5pt;")
        hl.addWidget(self.lbl_kind)
        for w in (chip, self.lbl_name, self.lbl_range, self.lbl_kind):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.lbl_name.setText(" ")
        self.lbl_range.setText(" ")
        lay.addWidget(head)

        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(30, 2, 10, 10)
        bl.setSpacing(8)
        info = ctx.info
        self.name_edit = None
        if mark.kind in ("region", "cut"):
            self.name_edit = QLineEdit()
            self.name_edit.setPlaceholderText(default_name(mark, ctx.marks))
            self.name_edit.setText(mark.name)
            self.name_edit.setToolTip("Name der Markierung")
            self.name_edit.editingFinished.connect(self._rename)
            bl.addWidget(self.name_edit)

        self.spins = {}
        if mark.kind != "crop":
            grid = QGridLayout()
            grid.setHorizontalSpacing(4)
            grid.setVerticalSpacing(6)
            row = 0
            for which, label in (("start", "Start"), ("end", "Ende")):
                if (which == "start" and mark.kind == "intro") or (which == "end" and mark.kind == "outro"):
                    continue
                lbl = QLabel(label)
                lbl.setObjectName("muted")
                spin = TimeSpin(info["dur"], info["fps"])
                spin.setKeyboardTracking(False)
                spin.valueChanged.connect(lambda v, w=which: self._time_changed(w, v))
                spin.editingFinished.connect(lambda: ctx.commit("Zeit geändert"))
                self.spins[which] = spin
                grid.addWidget(lbl, row, 0)
                grid.addWidget(spin, row, 1)
                grid.addWidget(_icon_button("target", f"{label} auf die Abspielposition setzen",
                                            lambda _=False, w=which: self._to_now(w)), row, 2)
                grid.addWidget(_icon_button("goto", f"Zum {label} springen",
                                            lambda _=False, w=which: self._jump(w)), row, 3)
                row += 1
            grid.setColumnStretch(1, 1)
            bl.addLayout(grid)

        self.method_group = None
        if mark.kind == "region":
            lbl = QLabel("Entfernen durch")
            lbl.setObjectName("muted")
            bl.addWidget(lbl)
            seg = QFrame()
            seg.setObjectName("seggroup")
            sl = QGridLayout(seg)
            sl.setContentsMargins(2, 2, 2, 2)
            sl.setSpacing(2)
            methods = ctx.methods()
            self.method_group = QButtonGroup(self)
            for n, (key, text, tip) in enumerate(methods):
                b = QPushButton(text)
                b.setObjectName("seg")
                b.setCheckable(True)
                b.setToolTip(tip)
                b.setFocusPolicy(Qt.NoFocus)
                b.setProperty("key", key)
                self.method_group.addButton(b)
                sl.addWidget(b, n // 3, n % 3)  # eingebaute Arten oben, Plugin-Arten darunter
            self.method_group.buttonClicked.connect(lambda b: ctx.set_method(mark, b.property("key")))
            bl.addWidget(seg)

        if mark.kind == "region":
            self.lbl_rect = QLabel()
            self.lbl_rect.setObjectName("muted")
            bl.addWidget(self.lbl_rect)
        else:
            self.lbl_rect = None

        act = QHBoxLayout()
        act.setSpacing(6)
        if mark.kind == "region":
            b = KeyButton("Vorschau", "P", theme.icon("eye", size=16))
            b.setToolTip("Diese Stelle testweise rendern und Vorher/Nachher vergleichen")
            b.clicked.connect(ctx.preview)
            act.addWidget(b, 1)
        if mark.kind == "crop":
            b = KeyButton("Ränder erkennen", "A", theme.icon("scan", size=16))
            b.setToolTip("Schwarze Ränder automatisch erkennen")
            b.clicked.connect(ctx.detect)
            act.addWidget(b, 1)
            act.addWidget(_icon_button("reset", "Zuschnitt zurücksetzen", ctx.reset_crop))
        if mark.kind not in ("region", "crop"):
            act.addStretch(1)
        act.addWidget(_icon_button("edit", "Genaue Werte bearbeiten …", lambda: ctx.edit(mark.id)))
        act.addWidget(_icon_button("trash", "Markierung löschen (Entf)", lambda: ctx.delete(mark.id), theme.DANGER))
        bl.addLayout(act)
        lay.addWidget(self.body)
        self.update_texts()
        self.set_selected(False)

    # ----- Aktionen
    def _rename(self):
        name = self.name_edit.text().strip()
        if name != self.m.name:
            self.m.name = name
            self.ctx.commit("Umbenannt")

    def _time_changed(self, which, v):
        if self._busy:
            return
        m = self.m
        if which == "start":
            if m.end is not None and v >= m.end - 0.04:
                return
            m.start = v
        else:
            if v <= m.start + 0.04:
                return
            m.end = v
        self.ctx.seek(v)
        self.ctx.changed()

    def _to_now(self, which):
        t = self.ctx.now()
        m = self.m
        if which == "start" and m.end is not None and t >= m.end - 0.04:
            self.ctx.status("Der Start muss vor dem Ende liegen.")
            return
        if which == "end" and t <= m.start + 0.04:
            self.ctx.status("Das Ende muss nach dem Start liegen.")
            return
        setattr(m, which, t)
        self.ctx.commit("Zeit gesetzt")

    def _jump(self, which):
        t = getattr(self.m, which)
        if t is None:
            return
        self.ctx.seek(t)

    # ----- Anzeige
    def set_selected(self, sel):
        self.body.setVisible(sel)
        self.setProperty("selected", "true" if sel else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def update_texts(self):
        m, ctx = self.m, self.ctx
        self.lbl_name.setText(display_name(m, ctx.marks))
        self.lbl_range.setText(range_text(m, ctx.now(), ctx.scale()))
        if m.kind == "region":
            label = ctx.method_label(m.method or ctx.default_method())
            self.lbl_kind.setText(label)
            for b in self.method_group.buttons():
                b.setChecked(b.property("key") == (m.method or ctx.default_method()))
        self._busy = True
        for which, spin in self.spins.items():
            v = getattr(m, which)
            if v is None:
                v = ctx.now() if which == "end" else 0.0
            if not spin.hasFocus() and abs(spin.value() - v) > 1e-4:
                spin.setValue(v)
        self._busy = False
        if self.lbl_rect is not None and m.rect:
            sx, sy = ctx.scale()
            x, y, w, h = m.rect
            self.lbl_rect.setText(f"Bereich: {round(w * sx)}×{round(h * sy)} px bei {round(x * sx)}, {round(y * sy)}")
