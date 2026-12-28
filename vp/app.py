"""Hauptfenster des Videoputzers."""
import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import asdict

from PySide6.QtCore import Qt, QUrl, Signal, QObject, QSettings, QSize
from PySide6.QtGui import QKeySequence, QShortcut, QIcon, QImage, QColor
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QPushButton, QLabel, QComboBox,
    QFileDialog, QMessageBox, QProgressDialog, QStackedWidget, QToolButton, QSlider, QScrollBar, QScrollArea, QFrame,
    QButtonGroup, QLineEdit, QAbstractSpinBox, QListWidget,
)

from . import media, theme, plugins, overlay_scan
from .library import LibraryClip, Insert
from .media import Mark, fmt_time
from .widgets import VideoView, Timeline, RegionItem, Seeker, Switch, KeyButton
from .dialogs import (EditMarkDialog, PreviewDialog, HelpDialog, BatchLoudnormDialog,
                      OverlayCandidatesDialog, LibraryClipDialog)
from .jobs import Job
from .plugin_dialog import PluginDialog
from .cards import MarkCard, display_name

APP = "Videoputzer"
LOUDNESS = [(-16, "Standard (−16 LUFS)"), (-14, "Laut / Streaming (−14 LUFS)"), (-23, "TV-Norm (−23 LUFS)")]
VIDEO_FILTER = "Videos (*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.wmv *.flv *.ts *.mts *.m2ts *.mpg *.mpeg);;Alle Dateien (*)"
MODES = (("overlay", "Einblendung", "overlay", "R", "Einblendungen entfernen"),
         ("cut", "Schneiden", "cut", "X", "Intro, Outro und Stücke herausschneiden"),
         ("crop", "Zuschneiden", "crop", "C", "Bildränder abschneiden"))
MODE_HINT = {
    "overlay": "Rechteck über die Einblendung ziehen  ·  E, sobald sie verschwunden ist",
    "cut": "I Intro endet  ·  X Stück Anfang/Ende  ·  O Outro beginnt",
    "crop": "Kanten des blauen Rahmens nach innen ziehen  ·  A erkennt schwarze Ränder",
}
THUMBS, THUMB_H = 160, 38


def resource(rel):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, rel)


def short_time(t):
    return fmt_time(t).split(".")[0]


def megabytes(n):
    if n >= 1e9:
        return f"{n / 1e9:.2f} GB".replace(".", ",")
    return f"{n / 1e6:.0f} MB" if n >= 1e8 else f"{n / 1e6:.1f} MB".replace(".", ",")


class Loader(QObject):
    """Hintergrundanalysen; Ergebnisse tragen den Pfad, damit veraltete verworfen werden."""
    keyframes = Signal(str, list)
    thumb = Signal(str, float, QImage)
    wave = Signal(str, object)
    borders = Signal(str, object)
    overlays = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.gen = 0

    def _bg(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def start(self, path, info):
        self.gen += 1
        gen = self.gen

        def kf():
            try:
                k = media.keyframes(path, info["start"])
            except Exception:  # noqa: BLE001
                k = []
            self.keyframes.emit(path, k)

        def th():
            def frame(t, w, h, buf):
                self.thumb.emit(path, t, QImage(buf, w, h, w * 3, QImage.Format_RGB888).copy())
            try:
                media.thumbnails(path, info, THUMBS, THUMB_H, frame, stop=lambda: gen != self.gen)
            except Exception:  # noqa: BLE001
                pass

        def wv():
            try:
                w = media.waveform(path) if info["audio"] else []
            except Exception:  # noqa: BLE001
                w = []
            self.wave.emit(path, w)

        for fn in (kf, th, wv):
            self._bg(fn)

    def detect(self, path, info):
        def work():
            try:
                r = media.detect_borders(path, info)
            except Exception:  # noqa: BLE001
                r = None
            self.borders.emit(path, r)
        self._bg(work)

    def scan_overlays(self, path, info):
        def work():
            try:
                r = overlay_scan.scan(path, info)
            except Exception:  # noqa: BLE001
                r = []
            self.overlays.emit(path, r)
        self._bg(work)


def label(text, name=None):
    lb = QLabel(text)
    if name:
        lb.setObjectName(name)
    return lb


def tool(icon_name, tip, fn, size=18, box=34):
    b = QToolButton()
    b.setIcon(theme.icon(icon_name, size=size))
    b.setIconSize(QSize(size, size))
    b.setToolTip(tip)
    b.setFixedSize(box, box)
    b.setFocusPolicy(Qt.NoFocus)
    b.clicked.connect(fn)
    return b


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP)
        self.setMinimumSize(1180, 720)
        self.settings = QSettings(APP, APP)
        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1440, 900)
        self.path, self.info, self.native, self.kfs = None, None, None, None
        self.marks, self.items, self.sel, self.next_id = [], {}, None, 1
        self.library, self.next_clip_id, self._clip_infos = [], 1, {}
        self.history, self.hidx = [], -1
        self.pos_ms = 0
        self.mode = "overlay"
        self.cards = {}
        self.job, self._tmp, self.preview_dlg, self.preview_n = None, None, None, 0
        self.detecting = False
        self.scanning = False

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.plugins = plugins.Manager(self.settings)
        threading.Thread(target=self.plugins.prune_cache, daemon=True).start()
        self.loader = Loader()
        self.loader.keyframes.connect(self.on_keyframes)
        self.loader.thumb.connect(lambda p, t, img: p == self.path and self.timeline.add_thumb(t, img))
        self.loader.wave.connect(self.on_wave)
        self.loader.borders.connect(self.on_borders)
        self.loader.overlays.connect(self.on_overlays)

        root = QWidget()
        rl = QVBoxLayout(root)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        rl.addWidget(self._build_header())
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_empty())
        self.pages.addWidget(self._build_editor())
        rl.addWidget(self.pages, 1)
        self.setCentralWidget(root)
        self.hint = label("", None)
        self.statusBar().addPermanentWidget(self.hint)
        self.statusBar().setSizeGripEnabled(False)
        self.setAcceptDrops(True)

        # --- Signale
        self.player.positionChanged.connect(self.on_position)
        self.player.playbackStateChanged.connect(self.on_state)
        self.player.errorOccurred.connect(lambda e, s: self.statusBar().showMessage(f"Wiedergabefehler: {s}"))
        self.view.video.nativeSizeChanged.connect(self.on_native_size)
        self.player.mediaStatusChanged.connect(self.ensure_native)
        self.view.video.videoSink().videoFrameChanged.connect(self.ensure_native)
        self.view.rect_drawn.connect(self.add_region)
        self.view.clicked.connect(self.toggle_play)
        self.view.item_double.connect(self.edit_mark)
        self.view.files_dropped.connect(self.open_file)
        self.timeline.seek.connect(lambda t: (self.drop_focus(), self.seek_to(t * 1000)))
        self.timeline.mark_clicked.connect(self.select)
        self.timeline.mark_double.connect(self.edit_mark)
        self.timeline.mark_edited.connect(self.on_mark_edited)
        self.timeline.mark_committed.connect(self.commit)
        self.timeline.view_changed.connect(self.sync_scroll)

        for keys, fn in (("Space", self.toggle_play), ("Left", lambda: self.step(-1)), ("Right", lambda: self.step(1)),
                         ("Shift+Left", lambda: self.jump(-5)), ("Shift+Right", lambda: self.jump(5)),
                         ("R", lambda: self.set_mode("overlay")), ("E", self.set_end), ("I", self.set_intro),
                         ("O", self.set_outro), ("X", self.toggle_cut), ("C", self.crop), ("A", self.detect_borders),
                         ("P", lambda: self.preview()), ("Del", self.delete_sel),
                         ("Esc", lambda: self.select(None)), ("+", lambda: self.timeline.zoom(1.6)),
                         ("-", lambda: self.timeline.zoom(1 / 1.6)), ("Ctrl+O", self.open_dialog),
                         ("Ctrl+S", self.export), ("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo),
                         ("Ctrl+Shift+Z", self.redo), ("F1", self.show_help)):
            QShortcut(QKeySequence(keys), self, fn)

        self.set_mode("overlay")
        self.refresh()
        self.update_header()

    # ================================================================== Aufbau
    def _build_header(self):
        h = QWidget()
        h.setObjectName("header")
        h.setFixedHeight(52)
        lay = QHBoxLayout(h)
        lay.setContentsMargins(14, 0, 12, 0)
        lay.setSpacing(10)
        logo = QLabel()
        logo.setFixedSize(28, 28)
        logo.setAlignment(Qt.AlignCenter)
        logo.setPixmap(theme.pixmap("logo", "#ffffff", 16))
        logo.setStyleSheet(f"background: {theme.ACCENT}; border-radius: 7px;")
        lay.addWidget(logo)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.lbl_file = label(APP, "title")
        self.lbl_meta = label("", "muted")
        self.lbl_meta.setStyleSheet("font-size: 8.5pt;")
        col.addStretch()
        col.addWidget(self.lbl_file)
        col.addWidget(self.lbl_meta)
        col.addStretch()
        lay.addLayout(col)
        sep = QFrame()
        sep.setFixedSize(1, 24)
        sep.setStyleSheet(f"background: {theme.BORDER2};")
        lay.addSpacing(4)
        lay.addWidget(sep)
        b_open = KeyButton("Öffnen", None, theme.icon("open", size=16))
        b_open.setToolTip("Video öffnen (Strg+O)")
        b_open.clicked.connect(self.open_dialog)
        lay.addWidget(b_open)
        self.btn_undo = tool("undo", "Rückgängig (Strg+Z)", self.undo)
        self.btn_redo = tool("redo", "Wiederholen (Strg+Y)", self.redo)
        lay.addWidget(self.btn_undo)
        lay.addWidget(self.btn_redo)
        lay.addStretch(1)
        self.lbl_saved = label("Automatisch gespeichert", "muted")
        self.lbl_saved.setToolTip("Markierungen werden bei jeder Änderung gespeichert und beim nächsten Öffnen "
                                  "desselben Videos wiederhergestellt.")
        lay.addWidget(self.lbl_saved)
        b_batch = KeyButton("Batch-Lautstärke", None, theme.icon("volume", size=16))
        b_batch.setToolTip("Mehrere Videos auf eine Ziel-Lautheit normalisieren (ohne KI)")
        b_batch.clicked.connect(self.show_batch)
        lay.addWidget(b_batch)
        lay.addWidget(tool("plugin", "Plugins verwalten (z. B. KI-Retusche)", self.show_plugins))
        lay.addWidget(tool("help", "Hilfe und Tastenkürzel (F1)", self.show_help))
        return h

    def _build_empty(self):
        page = QWidget()
        page.setObjectName("stage")
        page.setStyleSheet(f"QWidget#stage {{ background: {theme.BG}; }}")
        outer = QVBoxLayout(page)
        outer.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        col = QVBoxLayout()
        col.setSpacing(24)
        drop = QFrame()
        drop.setObjectName("drop")
        drop.setFixedWidth(640)
        dl = QVBoxLayout(drop)
        dl.setContentsMargins(32, 44, 32, 44)
        dl.setSpacing(14)
        ic = QLabel()
        ic.setPixmap(theme.pixmap("upload", theme.LINK, 44))
        ic.setAlignment(Qt.AlignCenter)
        dl.addWidget(ic)
        t = label("Video hierher ziehen", "h1")
        t.setAlignment(Qt.AlignCenter)
        dl.addWidget(t)
        f = label("MP4, MKV, MOV, AVI, WebM und weitere", "muted")
        f.setAlignment(Qt.AlignCenter)
        dl.addWidget(f)
        b = QPushButton("Video öffnen …")
        b.setObjectName("primary")
        b.setFixedWidth(200)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(self.open_dialog)
        br = QHBoxLayout()
        br.addStretch()
        br.addWidget(b)
        br.addStretch()
        dl.addLayout(br)
        col.addWidget(drop)
        self.recent_box = QWidget()
        self.recent_box.setFixedWidth(640)
        self.recent_lay = QVBoxLayout(self.recent_box)
        self.recent_lay.setContentsMargins(0, 0, 0, 0)
        self.recent_lay.setSpacing(6)
        col.addWidget(self.recent_box)
        row.addLayout(col)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(2)
        self.fill_recent()
        return page

    def _build_editor(self):
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # --- Werkzeugleiste
        rail = QWidget()
        rail.setObjectName("rail")
        rail.setFixedWidth(92)
        rv = QVBoxLayout(rail)
        rv.setContentsMargins(6, 12, 6, 12)
        rv.setSpacing(6)
        self.mode_group = QButtonGroup(self)
        self.mode_btns = {}
        for key, text, ic, k, tip in MODES:
            b = QToolButton()
            b.setObjectName("rail")
            b.setText(text)
            b.setIcon(theme.icon(ic, theme.MUTED, 22, on="#ffffff"))
            b.setIconSize(QSize(22, 22))
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setCheckable(True)
            b.setFixedSize(80, 58)
            b.setToolTip(f"{tip} ({k})")
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _=False, m=key: self.set_mode(m))
            self.mode_group.addButton(b)
            self.mode_btns[key] = b
            rv.addWidget(b)
            kb = label(k, "kbd")
            kb.setAlignment(Qt.AlignCenter)
            kr = QHBoxLayout()
            kr.addStretch()
            kr.addWidget(kb)
            kr.addStretch()
            kr.setContentsMargins(0, 0, 0, 6)
            rv.addLayout(kr)
        rv.addStretch()
        lay.addWidget(rail)

        # --- Mitte
        center = QWidget()
        cv = QVBoxLayout(center)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)
        stage = QWidget()
        stage.setObjectName("stage")
        sv = QVBoxLayout(stage)
        sv.setContentsMargins(12, 12, 12, 12)
        self.view = VideoView()
        self.view.setBackgroundBrush(QColor(theme.STAGE))
        self.player.setVideoOutput(self.view.video)
        self.seeker = Seeker(self.player, self.view.video.videoSink())
        sv.addWidget(self.view)
        cv.addWidget(stage, 1)
        cv.addWidget(self._build_transport())
        tlbox = QWidget()
        tlbox.setObjectName("tlbox")
        tv = QVBoxLayout(tlbox)
        tv.setContentsMargins(0, 6, 0, 6)
        tv.setSpacing(2)
        self.timeline = Timeline()
        for ic, tip, fn in (("minus", "Herauszoomen (−)", lambda: self.timeline.zoom(1 / 1.6)),
                            ("plus", "Hineinzoomen (+)", lambda: self.timeline.zoom(1.6)),
                            ("fit", "Ganzes Video zeigen", lambda: self.timeline.zoom_all())):
            self.timeline.add_zoom_button(tool(ic, tip, fn, size=14, box=24))
        tv.addWidget(self.timeline)
        self.tl_scroll = QScrollBar(Qt.Horizontal)
        self.tl_scroll.setFocusPolicy(Qt.NoFocus)
        self.tl_scroll.valueChanged.connect(lambda v: self.timeline.set_view(v / 1000, self.timeline.vlen))
        sr = QHBoxLayout()
        sr.setContentsMargins(Timeline.GUTTER, 0, Timeline.M, 0)
        sr.addWidget(self.tl_scroll)
        tv.addLayout(sr)
        cv.addWidget(tlbox)
        lay.addWidget(center, 1)

        # --- Seitenleiste
        side = QWidget()
        side.setObjectName("side")
        side.setFixedWidth(344)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(0)
        hd = QHBoxLayout()
        hd.setContentsMargins(16, 14, 16, 8)
        hd.addWidget(label("Markierungen", "title"))
        hd.addStretch()
        self.lbl_count = label("", "muted")
        hd.addWidget(self.lbl_count)
        sv.addLayout(hd)
        self.card_area = QScrollArea()
        self.card_area.setWidgetResizable(True)
        self.card_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        self.card_lay = QVBoxLayout(holder)
        self.card_lay.setContentsMargins(8, 0, 8, 8)
        self.card_lay.setSpacing(4)
        self.card_lay.addStretch(1)
        self.card_area.setWidget(holder)
        sv.addWidget(self.card_area, 1)
        self.lbl_nomarks = label("Noch keine Markierungen.\nRechteck über eine Einblendung ziehen\n"
                                 "oder mit I, X und O schneiden.", "muted")
        self.lbl_nomarks.setAlignment(Qt.AlignCenter)
        self.card_lay.insertWidget(0, self.lbl_nomarks)
        sv.addWidget(self._build_library())
        sv.addWidget(self._build_result())
        lay.addWidget(side)
        return page

    def _build_transport(self):
        bar = QWidget()
        bar.setObjectName("transport")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(6)
        self.btn_back = tool("prev", "Ein Bild zurück (←)", lambda: self.step(-1))
        self.btn_play = QPushButton()
        self.btn_play.setObjectName("play")
        self.btn_play.setFixedSize(40, 40)
        self.btn_play.setIconSize(QSize(18, 18))
        self.btn_play.setFocusPolicy(Qt.NoFocus)
        self.btn_play.setToolTip("Abspielen / Pause (Leertaste)")
        self.btn_play.clicked.connect(self.toggle_play)
        self.ic_play = theme.icon("play", theme.BG, 18)
        self.ic_pause = theme.icon("pause", theme.BG, 18)
        self.btn_play.setIcon(self.ic_play)
        self.btn_fwd = tool("next", "Ein Bild vor (→)", lambda: self.step(1))
        self.lbl_time = QLabel()
        self.lbl_time.setStyleSheet("font-family: Consolas; font-size: 10.5pt; margin: 0 8px;")
        self.lbl_time.setMinimumWidth(190)
        self.speed = QComboBox()
        for s in (0.25, 0.5, 1.0, 1.5, 2.0, 4.0):
            self.speed.addItem(f"{s:g}×".replace(".", ","), s)
        self.speed.setCurrentIndex(2)
        self.speed.setToolTip("Abspielgeschwindigkeit")
        self.speed.setFocusPolicy(Qt.NoFocus)
        self.speed.currentIndexChanged.connect(lambda: self.player.setPlaybackRate(self.speed.currentData()))
        self.ic_vol = theme.icon("volume", size=18)
        self.ic_mute = theme.icon("mute", theme.DANGER, 18)
        self.btn_mute = tool("volume", "Ton aus / an", self.toggle_mute)
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setFixedWidth(100)
        self.vol.setFocusPolicy(Qt.NoFocus)
        self.lbl_vol = label("", "muted")
        self.lbl_vol.setMinimumWidth(38)
        self.vol.valueChanged.connect(self.set_volume)
        self.vol.setValue(int(self.settings.value("volume", 80)))
        self.set_volume(self.vol.value())
        for w in (self.btn_back, self.btn_play, self.btn_fwd, self.lbl_time, self.speed):
            lay.addWidget(w)
        lay.addSpacing(8)
        for w in (self.btn_mute, self.vol, self.lbl_vol):
            lay.addWidget(w)
        lay.addStretch(1)

        def kb(text, key, tip, fn, ic=None):
            b = KeyButton(text, key, theme.icon(ic, size=16) if ic else None)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            return b
        self.btn_preview = kb("Vorschau", "P", "Ein paar Sekunden um die ausgewählte Einblendung testweise rendern",
                              lambda: self.preview(), "eye")
        self.btn_end = kb("Einblendung vorbei", "E", "Ende der offenen Einblendung auf die aktuelle Position setzen",
                          self.set_end)
        self.btn_scan = kb("Einblendungen suchen", None,
                           "Weitere Einblendungen/Wasserzeichen ohne KI suchen (statische Bereiche)",
                           self.scan_overlays, "scan")
        self.btn_intro = kb("Intro endet hier", "I", "Alles vor dieser Stelle wird entfernt", self.set_intro)
        self.btn_cut = kb("Stück entfernen", "X", "Anfang und danach Ende eines Stücks setzen, das herausgeschnitten wird",
                          self.toggle_cut)
        self.btn_outro = kb("Outro beginnt hier", "O", "Alles ab dieser Stelle wird entfernt", self.set_outro)
        self.btn_detect = kb("Ränder erkennen", "A", "Schwarze Ränder automatisch erkennen", self.detect_borders, "scan")
        self.btn_creset = kb("Zurücksetzen", None, "Zuschnitt auf das ganze Bild zurücksetzen", self.reset_crop, "reset")
        self.ctx_btns = {"overlay": (self.btn_preview, self.btn_end, self.btn_scan),
                         "cut": (self.btn_intro, self.btn_cut, self.btn_outro),
                         "crop": (self.btn_detect, self.btn_creset)}
        for btns in self.ctx_btns.values():
            for b in btns:
                lay.addWidget(b)
        return bar

    def _build_library(self):
        box = QWidget()
        box.setObjectName("library")
        v = QVBoxLayout(box)
        v.setContentsMargins(16, 10, 16, 4)
        v.setSpacing(6)
        hd = QHBoxLayout()
        hd.addWidget(label("Bibliothek", "title"))
        hd.addStretch()
        self.lbl_lib_count = label("", "muted")
        hd.addWidget(self.lbl_lib_count)
        v.addLayout(hd)
        self.lib_list = QListWidget()
        self.lib_list.setMaximumHeight(110)
        self.lib_list.setToolTip("Zusätzliche Videos, die ganz oder teilweise in die Timeline eingefügt werden. "
                                 "Doppelklick: In-/Out-Punkt und Einfügeposition bearbeiten.")
        self.lib_list.itemDoubleClicked.connect(lambda _i: self.library_edit())
        v.addWidget(self.lib_list)
        row = QHBoxLayout()
        row.setSpacing(6)
        for text, tip, fn in (
                ("Hinzufügen …", "Weiteres Video in die Bibliothek laden", self.library_add),
                ("An Position einfügen", "Ausgewählten Clip an der Abspielposition in die Timeline einfügen",
                 self.library_insert_now),
                ("Entfernen", "Ausgewählten Clip aus der Bibliothek entfernen", self.library_remove)):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(fn)
            row.addWidget(b)
        v.addLayout(row)
        return box

    # ================================================================== Batch / Overlay-Suche
    def show_batch(self):
        if self.job:
            return
        start = self.settings.value("last_dir", os.path.expanduser("~"))
        target = int(self.settings.value("loud_target", -16))
        BatchLoudnormDialog(self, LOUDNESS, target, start, VIDEO_FILTER).exec()

    def scan_overlays(self):
        if not self.info or self.scanning or self.job:
            return
        self.scanning = True
        self.update_enabled()
        self.status("Einblendungen werden gesucht (ohne KI) …")
        QApplication.setOverrideCursor(Qt.BusyCursor)
        self.loader.scan_overlays(self.path, self.info)

    def on_overlays(self, path, candidates):
        QApplication.restoreOverrideCursor()
        self.scanning = False
        self.update_enabled()
        if path != self.path:
            return
        # Bereits markierte Bereiche nicht erneut vorschlagen – aber nur bei
        # räumlicher UND zeitlicher Überlappung (wiederkehrendes Overlay).
        sx, sy = self.scale()
        fresh = overlay_scan.filter_marked(candidates, self.marks, (sx, sy), self.info["dur"])
        if not fresh:
            self.status("Keine weiteren Einblendungen gefunden.")
            return
        dlg = OverlayCandidatesDialog(self, fresh)
        if not dlg.exec():
            self.status("Vorschläge verworfen.")
            return
        chosen = dlg.selected()
        for c in chosen:
            x, y, w, h = c.rect
            self.marks.append(Mark(self.next_id, "region", c.start, c.end,
                                   [x / sx, y / sy, w / sx, h / sy]))
            self.next_id += 1
        self.rebuild_items()
        self.commit("Einblendungen gefunden")
        self.status(f"{len(chosen)} Einblendung(en) übernommen.")

    # ================================================================== Bibliothek
    def clip_info(self, clip):
        key = clip.path
        if key not in self._clip_infos:
            self._clip_infos[key] = media.probe(clip.path)
        return self._clip_infos[key]

    def resolved_inserts(self):
        out = []
        for clip in self.library:
            if clip.at is None:
                continue
            try:
                out.append(Insert(clip, self.clip_info(clip)))
            except Exception:  # noqa: BLE001 - fehlende Datei blockiert den Export nicht still
                raise ValueError(f"Bibliotheks-Clip nicht lesbar: {clip.display}")
        return out

    def refresh_library(self):
        self.lib_list.clear()
        for clip in self.library:
            try:
                dur = clip.duration(self.clip_info(clip))
                span = f"{fmt_time(clip.start)}–{fmt_time(clip.start + dur)}"
            except Exception:  # noqa: BLE001
                span = "Datei fehlt"
            where = f"eingefügt bei {fmt_time(clip.at)}" if clip.at is not None else "nicht eingefügt"
            self.lib_list.addItem(f"{clip.display}  ·  {span}  ·  {where}")
        self.lbl_lib_count.setText(str(len(self.library)) if self.library else "")

    def _selected_clip(self):
        row = self.lib_list.currentRow()
        return self.library[row] if 0 <= row < len(self.library) else None

    def library_add(self):
        if not self.info:
            return
        start = self.settings.value("last_dir", os.path.expanduser("~"))
        paths, _ = QFileDialog.getOpenFileNames(self, "Videos zur Bibliothek hinzufügen", start, VIDEO_FILTER)
        added = 0
        for path in paths:
            try:
                info = media.probe(path)
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, APP, f"{os.path.basename(path)} kann nicht geladen werden.\n\n{e}")
                continue
            clip = LibraryClip(self.next_clip_id, path)
            self.next_clip_id += 1
            self._clip_infos[path] = info
            self.library.append(clip)
            added += 1
        if added:
            self.commit("Bibliotheks-Clip hinzugefügt")
            self.status(f"{added} Clip(s) in der Bibliothek. „An Position einfügen“ schneidet ihn in die Timeline.")

    def library_remove(self):
        clip = self._selected_clip()
        if clip:
            self.library.remove(clip)
            self.commit("Bibliotheks-Clip entfernt")

    def library_insert_now(self):
        clip = self._selected_clip()
        if clip:
            clip.at = round(self.now(), 3)
            self.commit("Clip eingefügt")
            self.status(f"{clip.display} wird bei {fmt_time(clip.at)} eingefügt.")

    def library_edit(self):
        clip = self._selected_clip()
        if not clip or not self.info:
            return
        try:
            info = self.clip_info(clip)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, APP, f"Clip kann nicht geladen werden.\n\n{e}")
            return
        dlg = LibraryClipDialog(self, clip, info, self.info["dur"], self.info["fps"], self.now())
        if dlg.exec():
            clip.start, clip.end, clip.at = dlg.values()
            if clip.end >= info["dur"] - 0.04:
                clip.end = None
            self.commit("Bibliotheks-Clip bearbeitet")

    def _build_result(self):
        box = QWidget()
        box.setObjectName("result")
        v = QVBoxLayout(box)
        v.setContentsMargins(16, 14, 16, 16)
        v.setSpacing(10)
        v.addWidget(label("Ergebnis", "title"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        self.res = {}
        for i, (key, text) in enumerate((("len", "Länge"), ("video", "Video"), ("size", "Größe"), ("note", "Schnitte"),
                                         ("ai", "KI"))):
            k = label(text, "muted")
            val = QLabel()
            val.setWordWrap(True)
            grid.addWidget(k, i, 0, Qt.AlignTop)
            grid.addWidget(val, i, 1)
            self.res[key] = (k, val)
        grid.setColumnStretch(1, 1)
        v.addLayout(grid)
        self.chk_loud = Switch("Lautstärke angleichen")
        self.chk_loud.setToolTip("Lautheit nach EBU R128 angleichen (zweistufige Messung)")
        self.chk_loud.setChecked(self.settings.value("loud", True, type=bool))
        v.addWidget(self.chk_loud)
        self.loud_row = QWidget()
        lr = QHBoxLayout(self.loud_row)
        lr.setContentsMargins(0, 0, 0, 0)
        lr.addWidget(label("Ziel-Lautheit", "muted"))
        self.loud = QComboBox()
        for val, t in LOUDNESS:
            self.loud.addItem(t, val)
        self.loud.setCurrentIndex(max(0, self.loud.findData(int(self.settings.value("loud_target", -16)))))
        self.loud.setToolTip("Standard passt für die meisten Videos.")
        self.loud.setFocusPolicy(Qt.NoFocus)
        self.loud.setMinimumWidth(190)
        lr.addStretch()
        lr.addWidget(self.loud)
        v.addWidget(self.loud_row)
        self.chk_exact = Switch("Bildgenau schneiden")
        self.chk_exact.setToolTip("Schnitte exakt auf das Bild statt auf den nächsten Keyframe.\n"
                                  "Dafür wird das Video neu kodiert (gleicher Codec, gleiche Bitrate).")
        self.chk_exact.setChecked(self.settings.value("exact", False, type=bool))
        v.addWidget(self.chk_exact)
        self.btn_export = QPushButton("  Exportieren …")
        self.btn_export.setObjectName("primary")
        self.btn_export.setIcon(theme.icon("export", "#ffffff", 18))
        self.btn_export.setIconSize(QSize(18, 18))
        self.btn_export.setToolTip("Bereinigtes Video speichern (Strg+S)")
        self.btn_export.setCursor(Qt.PointingHandCursor)
        self.btn_export.setFocusPolicy(Qt.NoFocus)
        self.btn_export.clicked.connect(self.export)
        v.addWidget(self.btn_export)
        self.chk_loud.toggled.connect(self.loud_row.setVisible)
        self.loud_row.setVisible(self.chk_loud.isChecked())
        self.loud.currentIndexChanged.connect(self.update_result)
        for w in (self.chk_exact, self.chk_loud):
            w.toggled.connect(self.update_result)
        return box

    # ================================================================== Hilfen
    def show_help(self):
        HelpDialog(self).exec()

    def status(self, msg):
        self.statusBar().showMessage(msg)

    def scale(self):
        if self.native and self.info:
            return self.info["w"] / self.native.width(), self.info["h"] / self.native.height()
        return 1.0, 1.0

    def now(self):
        return self.pos_ms / 1000.0

    def tmpdir(self):
        if not self._tmp:
            self._tmp = tempfile.mkdtemp(prefix="videoputzer-")
        return self._tmp

    def mark_by_id(self, mid):
        return next((m for m in self.marks if m.id == mid), None)

    def methods(self):
        return [(k, t, media.METHOD_TIP[k]) for k, t in media.METHODS] + self.plugins.methods()

    def method_label(self, key):
        known = self.plugins.known_method(key)
        return dict(media.METHODS).get(key) or (known["method"]["label"] if known else key)

    def show_plugins(self):
        PluginDialog(self, self.plugins, self.plugins_changed).exec()
        self.plugins_changed()

    def plugins_changed(self):
        if self.preview_dlg:
            self.preview_dlg.set_methods(self.methods())
        self.refresh()

    def ai_clips(self, window=None):
        if not self.info or not self.native:
            return []
        return self.plugins.clips(self.path, self.info, self.marks, self.scale(), self.default_method(), window)

    def ai_steps(self, clips):
        steps = []
        for c in clips:
            if c.ready:
                try:
                    os.utime(c.path)
                except OSError:
                    pass
                continue
            m = self.mark_by_id(c.mark_id)
            name = display_name(m, self.marks) if m else "Einblendung"
            steps.append(self.plugins.runner_step(c, self.tmpdir(), f"{c.plugin['method']['label']}-Retusche „{name}“ "
                                                                     f"({c.frames} Bilder) …"))
        return steps

    def default_method(self):
        return self.settings.value("method", "delogo")

    def drop_focus(self):
        w = QApplication.focusWidget()
        if isinstance(w, (QLineEdit, QAbstractSpinBox)) or (w and isinstance(w.parent(), QAbstractSpinBox)):
            w.clearFocus()

    # ================================================================== Datei
    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        urls = [u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()]
        if urls:
            self.open_file(urls[0])

    def open_dialog(self):
        if self.job:
            return
        start = self.settings.value("last_dir", os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(self, "Video öffnen", start, VIDEO_FILTER)
        if path:
            self.open_file(path)

    def recent(self):
        r = self.settings.value("recent", [])
        if isinstance(r, str):
            r = [r]
        return [p for p in (r or []) if isinstance(p, str)]

    def fill_recent(self):
        while self.recent_lay.count():
            it = self.recent_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        files = [p for p in self.recent() if os.path.isfile(p)][:6]
        self.recent_box.setVisible(bool(files))
        if not files:
            return
        self.recent_lay.addWidget(label("Zuletzt bearbeitet", "muted"))
        for p in files:
            b = QPushButton()
            b.setObjectName("recent")
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setMinimumHeight(58)
            hl = QHBoxLayout(b)
            hl.setContentsMargins(12, 6, 12, 6)
            col = QVBoxLayout()
            col.setSpacing(0)
            n = label(os.path.basename(p))
            n.setStyleSheet("font-weight: 600;")
            d = label(os.path.dirname(p), "muted")
            d.setStyleSheet("font-size: 8.5pt;")
            col.addWidget(n)
            col.addWidget(d)
            hl.addLayout(col, 1)
            count = self.project_marks(p)
            info = label(f"{count} Markierung{'en' if count != 1 else ''}" if count else "", "muted")
            hl.addWidget(info)
            for w in (n, d, info):
                w.setAttribute(Qt.WA_TransparentForMouseEvents)
            b.clicked.connect(lambda _=False, p=p: self.open_file(p))
            self.recent_lay.addWidget(b)

    def open_file(self, path):
        if self.job:
            return
        try:
            info = media.probe(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, APP, f"Die Datei kann nicht geöffnet werden.\n\n{e}")
            return
        self.settings.setValue("last_dir", os.path.dirname(path))
        rec = [p for p in self.recent() if os.path.normcase(p) != os.path.normcase(path)]
        self.settings.setValue("recent", [path] + rec[:9])
        self.player.stop()
        self.clear_items()
        self.path, self.info, self.native, self.kfs = path, info, None, None
        self.marks, self.sel, self.next_id, self.pos_ms = [], None, 1, 0
        self.library, self.next_clip_id = [], 1
        self.load_project()
        self.history, self.hidx = [("Geöffnet", self.snapshot())], 0
        self.timeline.kfs = []
        self.timeline.set_duration(info["dur"], info["fps"])
        self.timeline.has_audio = info["audio"]
        self.loader.start(path, info)
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.pause()
        self.pages.setCurrentIndex(1)
        self.setWindowTitle(f"{os.path.basename(path)} – {APP}")
        self.set_mode("overlay")
        self.refresh()
        self.update_time()
        self.update_header()
        self.status(f"{len(self.marks)} gespeicherte Markierung(en) geladen" if self.marks else "Bereit")

    def update_header(self):
        loaded = self.info is not None
        self.lbl_saved.setVisible(loaded)
        self.lbl_meta.setVisible(loaded)
        if not loaded:
            self.lbl_file.setText(APP)
            self.hint.setText("Strg+O  Öffnen   ·   F1  Hilfe")
            return
        i = self.info
        vname = media.CODEC_NAME.get(i["vcodec"], i["vcodec"].upper())
        fps = f"{i['fps']:.3g}".replace(".", ",")
        br = f"{i['vbitrate'] / 1e6:.1f}".replace(".", ",")
        self.lbl_file.setText(os.path.basename(self.path))
        self.lbl_meta.setText(f"{vname} · {i['w']}×{i['h']} · {fps} fps · {br} Mbit/s · {short_time(i['dur'])}")
        self.lbl_file.setToolTip(self.path)

    def on_keyframes(self, path, kfs):
        if path != self.path:
            return
        self.kfs = kfs
        self.timeline.kfs = kfs
        self.timeline.update()
        self.update_result()

    def on_wave(self, path, wave):
        if path == self.path:
            self.timeline.set_wave(wave, bool(self.info and self.info["audio"]))

    def ensure_native(self, *_):
        # Qt meldet nativeSizeChanged nicht, wenn das neue Video dieselbe Auflösung hat wie das vorige.
        if self.native is None and self.info:
            size = self.view.video.nativeSize()
            if not size.isEmpty():
                self.on_native_size(size)

    def on_native_size(self, size):
        if size.isEmpty() or not self.info:
            return
        self.native = size
        self.view.set_video_size(size)
        self.rebuild_items()
        self.refresh()

    # ================================================================== Projekt / Verlauf
    @staticmethod
    def project_path(path):
        base = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP, "projekte")
        os.makedirs(base, exist_ok=True)
        key = hashlib.sha1(os.path.abspath(path).lower().encode("utf-8")).hexdigest()
        return os.path.join(base, key + ".json")

    def project_file(self):
        return self.project_path(self.path)

    def project_marks(self, path):
        try:
            with open(self.project_path(path), encoding="utf-8") as f:
                return len(json.load(f).get("marks", []))
        except (OSError, ValueError, AttributeError):
            return 0

    def save_project(self):
        if not self.path:
            return
        try:
            with open(self.project_file(), "w", encoding="utf-8") as f:
                json.dump({"path": self.path, "marks": [asdict(m) for m in self.marks],
                           "library": [asdict(c) for c in self.library]}, f, indent=1)
        except OSError as e:
            self.status(f"Markierungen konnten nicht gespeichert werden: {e}")

    def load_project(self):
        try:
            with open(self.project_file(), encoding="utf-8") as f:
                d = json.load(f)
            self.marks = [Mark(**m) for m in d.get("marks", [])]
            # Ältere Projektdateien haben keine Bibliothek -> leer (rückwärtskompatibel)
            self.library = [LibraryClip(**c) for c in d.get("library", [])]
        except (OSError, ValueError, TypeError):
            self.marks, self.library = [], []
        self.next_id = max((m.id for m in self.marks), default=0) + 1
        self.next_clip_id = max((c.id for c in self.library), default=0) + 1

    def snapshot(self):
        return {"marks": [asdict(m) for m in self.marks],
                "library": [asdict(c) for c in self.library]}

    def commit(self, label_):
        snap = self.snapshot()
        if self.history and self.history[self.hidx][1] == snap:
            self.refresh()
            return
        del self.history[self.hidx + 1:]
        self.history.append((label_, snap))
        if len(self.history) > 200:
            self.history.pop(0)
        self.hidx = len(self.history) - 1
        self.save_project()
        self.refresh()

    def restore(self, snap):
        if isinstance(snap, list):  # alter Verlauf nur mit Markierungen
            snap = {"marks": snap, "library": []}
        self.marks = [Mark(**copy.deepcopy(d)) for d in snap.get("marks", [])]
        self.library = [LibraryClip(**copy.deepcopy(d)) for d in snap.get("library", [])]
        self.next_id = max(self.next_id, max((m.id for m in self.marks), default=0) + 1)
        self.next_clip_id = max(self.next_clip_id, max((c.id for c in self.library), default=0) + 1)
        if self.mark_by_id(self.sel) is None:
            self.sel = None
        self.rebuild_items()
        self.save_project()
        self.refresh()

    def undo(self):
        if self.job or self.hidx <= 0:
            return
        lbl = self.history[self.hidx][0]
        self.hidx -= 1
        self.restore(self.history[self.hidx][1])
        self.status(f"Rückgängig: {lbl}")

    def redo(self):
        if self.job or self.hidx >= len(self.history) - 1:
            return
        self.hidx += 1
        self.restore(self.history[self.hidx][1])
        self.status(f"Wiederholt: {self.history[self.hidx][0]}")

    # ================================================================== Modus
    def set_mode(self, mode):
        if mode == "crop" and self.info and not self.ensure_crop():
            return
        self.mode = mode
        self.mode_btns[mode].setChecked(True)
        for key, btns in self.ctx_btns.items():
            for b in btns:
                b.setVisible(key == mode)
        self.view.draw_enabled = mode != "crop"
        self.view.setCursor(Qt.ArrowCursor if mode == "crop" else Qt.CrossCursor)
        for it in self.items.values():
            if it.is_crop:
                it.set_interactive(mode == "crop")
        if self.info:
            self.hint.setText(MODE_HINT[mode])
        if mode == "crop" and self.info:
            crop = next((m for m in self.marks if m.kind == "crop"), None)
            if crop and self.sel != crop.id:
                self.select(crop.id)
        elif self.sel is not None:
            m = self.mark_by_id(self.sel)
            if m and self.mode_of(m) != mode:
                self.select(None)

    @staticmethod
    def mode_of(m):
        return {"region": "overlay", "crop": "crop"}.get(m.kind, "cut")

    def ensure_crop(self):
        if next((m for m in self.marks if m.kind == "crop"), None):
            return True
        if not self.native:
            self.status("Videogröße noch unbekannt – kurz abspielen.")
            return False
        m = self.new_mark("crop", 0.0, None, [0.0, 0.0, self.native.width(), self.native.height()])
        self.sel = m.id
        self.rebuild_items()
        self.commit("Zuschnitt angelegt")
        return True

    # ================================================================== Wiedergabe
    def set_volume(self, v):
        self.audio.setVolume(v / 100)
        self.lbl_vol.setText(f"{v} %")
        self.vol.setToolTip(f"Lautstärke {v} %")
        self.settings.setValue("volume", v)

    def toggle_mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.btn_mute.setIcon(self.ic_mute if self.audio.isMuted() else self.ic_vol)

    def toggle_play(self):
        if not self.info:
            return
        self.drop_focus()
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            if self.pos_ms >= self.info["dur"] * 1000 - 50:
                self.seek_to(0)
            self.player.play()

    def on_state(self, st):
        playing = st == QMediaPlayer.PlayingState
        self.btn_play.setIcon(self.ic_pause if playing else self.ic_play)
        self.btn_play.setToolTip(("Pause" if playing else "Abspielen") + " (Leertaste)")

    def seek_to(self, ms):
        if not self.info:
            return
        self.pos_ms = int(max(0, min(self.info["dur"] * 1000, ms)))
        self.seeker.seek(self.pos_ms)
        self.update_time()

    def seek_sec(self, t):
        self.player.pause()
        self.seek_to(t * 1000)
        self.timeline.follow()

    def step(self, n):
        if not self.info:
            return
        self.player.pause()
        fps = self.info["fps"]
        frame = round(self.pos_ms / 1000 * fps) + n
        self.seek_to(frame * 1000 / fps + 1)

    def jump(self, s):
        self.seek_to(self.pos_ms + s * 1000)

    def on_position(self, ms):
        if not self.seeker.idle():
            return
        self.pos_ms = ms
        self.update_time()
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.timeline.follow()

    def update_time(self):
        t = self.now()
        if self.info:
            self.lbl_time.setText(f"{fmt_time(t, ms=True)} <span style='color:{theme.DIM}'>/ "
                                  f"{fmt_time(self.info['dur'])}</span>")
        else:
            self.lbl_time.setText("")
        self.timeline.pos = t
        self.timeline.update()
        self.update_overlay()
        if any(m.end is None and m.kind in ("region", "cut") for m in self.marks):
            self.refresh_list_texts()
            self.update_enabled()

    def update_overlay(self):
        t = self.now()
        for it in self.items.values():
            m = it.mark
            if m.kind == "crop":
                it.setVisible(True)
                continue
            end = m.end if m.end is not None else float("inf")
            it.setVisible(m.id == self.sel or (m.start - 0.05 <= t <= end + 0.05))

    def sync_scroll(self):
        tl = self.timeline
        self.tl_scroll.blockSignals(True)
        self.tl_scroll.setRange(0, max(0, int((tl.dur - tl.vlen) * 1000)))
        self.tl_scroll.setPageStep(max(1, int(tl.vlen * 1000)))
        self.tl_scroll.setSingleStep(max(1, int(tl.vlen * 100)))
        self.tl_scroll.setValue(int(tl.v0 * 1000))
        self.tl_scroll.setEnabled(tl.vlen < tl.dur - 1e-6)
        self.tl_scroll.blockSignals(False)

    # ================================================================== Markierungen
    def new_mark(self, kind, start, end=None, rect=None):
        m = Mark(self.next_id, kind, start, end, rect)
        if kind == "region":
            m.method = self.default_method()
        self.next_id += 1
        self.marks.append(m)
        return m

    def clear_items(self):
        for it in self.items.values():
            self.view.scene_.removeItem(it)
        self.items.clear()

    def rebuild_items(self):
        self.clear_items()
        if not self.native:
            return
        for m in self.marks:
            if m.kind in ("region", "crop") and m.rect:
                it = RegionItem(m, self.view.vrect, self.commit, lambda mk: self.select(mk.id),
                                lambda mk: self.edit_mark(mk.id))
                self.view.scene_.addItem(it)
                self.items[m.id] = it
                it.set_selected(m.id == self.sel)
                if it.is_crop:
                    it.set_interactive(self.mode == "crop")
        self.update_overlay()

    def add_region(self, r):
        if not self.info:
            return
        m = self.new_mark("region", self.now(), None, [r.x(), r.y(), r.width(), r.height()])
        self.sel = m.id
        self.rebuild_items()
        self.commit("Einblendung markiert")
        self.select(m.id)
        self.status(f"Einblendung markiert ab {fmt_time(m.start)} – E drücken, sobald sie verschwunden ist.")

    def set_end(self):
        if not self.info:
            return
        t = self.now()
        open_ = [m for m in self.marks if m.end is None and m.kind == "region"]
        m = max(open_, key=lambda m: m.id) if open_ else self.mark_by_id(self.sel)
        if not m or m.kind in ("outro", "crop"):
            self.status("Keine offene Einblendung.")
            return
        if t <= m.start:
            self.status("Das Ende muss nach dem Start liegen.")
            return
        m.end = t
        self.sel = m.id
        self.commit("Ende gesetzt")
        self.select(m.id)
        self.status(f"{display_name(m, self.marks)}: {fmt_time(m.start)} – {fmt_time(m.end)}")

    def set_intro(self):
        if not self.info:
            return
        self.marks = [m for m in self.marks if m.kind != "intro"]
        m = self.new_mark("intro", 0.0, self.now())
        self.sel = m.id
        self.commit("Intro gesetzt")
        self.select(m.id)

    def set_outro(self):
        if not self.info:
            return
        self.marks = [m for m in self.marks if m.kind != "outro"]
        m = self.new_mark("outro", self.now(), None)
        self.sel = m.id
        self.commit("Outro gesetzt")
        self.select(m.id)

    def toggle_cut(self):
        if not self.info:
            return
        t = self.now()
        open_ = [m for m in self.marks if m.kind == "cut" and m.end is None]
        if open_:
            m = open_[-1]
            m.start, m.end = min(m.start, t), max(m.start, t)
            if m.end - m.start < 0.04:
                self.marks.remove(m)
                self.sel = None
                self.status("Stück zu kurz – verworfen.")
                self.commit("Stück verworfen")
                return
            self.sel = m.id
            self.commit("Stück-Ende gesetzt")
            self.select(m.id)
            self.status(f"Wird entfernt: {fmt_time(m.start)} – {fmt_time(m.end)}")
        else:
            m = self.new_mark("cut", t)
            self.sel = m.id
            self.commit("Stück-Anfang gesetzt")
            self.select(m.id)
            self.status(f"Stück beginnt bei {fmt_time(t)} – an der Endstelle erneut X drücken.")

    def crop(self):
        if not self.info:
            return
        self.set_mode("crop")

    def reset_crop(self):
        m = next((m for m in self.marks if m.kind == "crop"), None)
        if not m or not self.native:
            return
        m.rect = [0.0, 0.0, self.native.width(), self.native.height()]
        self.rebuild_items()
        self.commit("Zuschnitt zurückgesetzt")

    def detect_borders(self):
        if not self.info or self.detecting:
            return
        self.set_mode("crop")
        if self.mode != "crop":
            return
        self.detecting = True
        self.update_enabled()
        self.status("Schwarze Ränder werden gesucht …")
        QApplication.setOverrideCursor(Qt.BusyCursor)
        self.loader.detect(self.path, self.info)

    def on_borders(self, path, r):
        QApplication.restoreOverrideCursor()
        self.detecting = False
        self.update_enabled()
        if path != self.path or not self.native:
            return
        m = next((m for m in self.marks if m.kind == "crop"), None)
        if not m:
            return
        if not r or (r[2] >= self.info["w"] - 2 and r[3] >= self.info["h"] - 2):
            self.status("Keine schwarzen Ränder gefunden.")
            return
        sx, sy = self.scale()
        x, y, w, h = r
        m.rect = [x / sx, y / sy, w / sx, h / sy]
        self.rebuild_items()
        self.commit("Ränder erkannt")
        self.select(m.id)
        self.status(f"Ränder erkannt: Bild {w}×{h} ab {x}, {y}")

    def set_method(self, m, key):
        m.method = key
        self.settings.setValue("method", key)
        self.commit("Entfernungsart geändert")

    def edit_mark(self, mid):
        m = self.mark_by_id(mid)
        if not m or not self.info:
            return
        self.select(mid)
        self.player.pause()
        dlg = EditMarkDialog(self, m, self.info, self.scale(), self.now())
        if dlg.exec():
            m.start, m.end, m.rect = dlg.values()
            self.rebuild_items()
            self.commit("Markierung bearbeitet")

    def delete_mark(self, mid):
        m = self.mark_by_id(mid)
        if not m:
            return
        self.marks.remove(m)
        if self.sel == mid:
            self.sel = None
        self.rebuild_items()
        self.commit(f"{display_name(m, self.marks + [m])} gelöscht")

    def delete_sel(self):
        if self.sel is not None:
            self.delete_mark(self.sel)

    def select(self, mid):
        self.drop_focus()
        self.sel = mid if self.mark_by_id(mid) else None
        m = self.mark_by_id(self.sel)
        if m and self.mode_of(m) != self.mode:
            self.set_mode(self.mode_of(m))
        for i, it in self.items.items():
            it.set_selected(i == self.sel)
        for i, c in self.cards.items():
            c.set_selected(i == self.sel)
        if self.sel in self.cards:
            card = self.cards[self.sel]
            QApplication.processEvents()
            self.card_area.ensureWidgetVisible(card, 0, 8)
        self.timeline.sel = self.sel
        self.timeline.update()
        self.update_overlay()
        self.update_enabled()

    def on_mark_edited(self):
        self.update_overlay()
        self.refresh_list_texts()
        self.timeline.update()
        self.update_result()

    def refresh(self):
        if self.mark_by_id(self.sel) is None:
            self.sel = None
        # Karten neu aufbauen
        for c in self.cards.values():
            self.card_lay.removeWidget(c)
            c.deleteLater()
        self.cards = {}
        if self.info:
            order = {"crop": 0}
            for m in sorted(self.marks, key=lambda m: (order.get(m.kind, 1), m.start, m.id)):
                c = MarkCard(m, self)
                self.card_lay.insertWidget(self.card_lay.count() - 1, c)
                c.set_selected(m.id == self.sel)
                self.cards[m.id] = c
        self.refresh_library()
        self.lbl_nomarks.setVisible(not self.marks)
        self.lbl_count.setText(str(len(self.marks)) if self.marks else "")
        for i, it in self.items.items():
            it.set_selected(i == self.sel)
        self.timeline.marks = self.marks
        self.timeline.sel = self.sel
        self.timeline.update()
        self.update_overlay()
        self.update_enabled()
        self.update_result()

    def refresh_list_texts(self):
        for c in self.cards.values():
            c.update_texts()

    # MarkCard-Kontext
    def changed(self):
        self.on_mark_edited()

    def seek(self, t):
        self.seek_sec(t)

    def edit(self, mid):
        self.edit_mark(mid)

    def delete(self, mid):
        self.delete_mark(mid)

    def detect(self):
        self.detect_borders()

    def update_enabled(self):
        loaded = self.info is not None
        busy = self.job is not None
        for w in (self.btn_back, self.btn_play, self.btn_fwd, self.speed, self.btn_intro, self.btn_outro,
                  self.btn_cut, self.timeline):
            w.setEnabled(loaded)
        self.btn_preview.setEnabled(loaded and not busy)
        self.btn_detect.setEnabled(loaded and not busy and not self.detecting)
        self.btn_scan.setEnabled(loaded and not busy and not self.scanning)
        self.btn_creset.setEnabled(loaded and any(m.kind == "crop" for m in self.marks))
        sel = self.mark_by_id(self.sel)
        timed = sel is not None and sel.kind != "crop"
        open_cut = any(m.kind == "cut" and m.end is None for m in self.marks)
        self.btn_cut.set_text("Stück endet hier" if open_cut else "Stück entfernen")
        self.btn_end.setEnabled(loaded and (any(m.end is None and m.kind == "region" for m in self.marks) or timed))
        can_undo, can_redo = self.hidx > 0, self.hidx < len(self.history) - 1
        self.btn_undo.setEnabled(can_undo and not busy)
        self.btn_redo.setEnabled(can_redo and not busy)
        self.btn_undo.setToolTip(f"Rückgängig: {self.history[self.hidx][0]} (Strg+Z)" if can_undo else "Rückgängig (Strg+Z)")
        self.btn_redo.setToolTip(f"Wiederholen: {self.history[self.hidx + 1][0]} (Strg+Y)" if can_redo
                                 else "Wiederholen (Strg+Y)")

    def current_plan(self, out=None, tmpdir=None, clips=None, overwrite=False, overwrite_identity=None):
        return media.plan_export(self.path, out or self.path, self.info, self.marks, self.default_method(),
                                 self.loud.currentData() if self.chk_loud.isChecked() else None,
                                 self.scale(), self.kfs, self.chk_exact.isChecked(), tmpdir=tmpdir,
                                 clips=self.ai_clips() if clips is None else clips,
                                 inserts=self.resolved_inserts(), overwrite=overwrite,
                                 overwrite_identity=overwrite_identity)

    def update_result(self):
        r = self.res
        for k, (a, b) in r.items():
            a.setVisible(k not in ("note", "ai"))
            b.setVisible(k not in ("note", "ai"))
        if not self.info:
            for _, b in r.values():
                b.setText("–")
            self.btn_export.setEnabled(False)
            return
        dur = self.info["dur"]
        kept = sum(b - a for a, b in media.keep_intervals(self.marks, dur))
        r["len"][1].setText(f"{short_time(dur)} → <b>{short_time(kept)}</b>" if abs(kept - dur) > 0.05
                            else short_time(dur))
        try:
            orig = os.path.getsize(self.path)
        except OSError:
            orig = 0
        clips = self.ai_clips()
        try:
            plan = self.current_plan(clips=clips)
        except ValueError as e:
            r["video"][1].setText(f"<span style='color:{theme.MUTED}'>{e}</span>")
            r["size"][1].setText(megabytes(orig) if orig else "–")
            self.btn_export.setEnabled(False)
            return
        r["len"][1].setText(f"{short_time(dur)} → <b>{short_time(plan.total)}</b>" if abs(plan.total - dur) > 0.05
                            else short_time(dur))
        r["video"][1].setText(plan.mode)
        r["video"][1].setToolTip(plan.summary)
        r["size"][1].setText(f"ca. {megabytes(plan.size)} (Original {megabytes(orig)})" if plan.size and orig
                             else "–")
        if plan.note:
            r["note"][0].setVisible(True)
            r["note"][1].setVisible(True)
            r["note"][1].setText(plan.note)
        if clips:
            todo = sum(c.frames for c in clips if not c.ready)
            n = len(clips)
            r["ai"][0].setVisible(True)
            r["ai"][1].setVisible(True)
            r["ai"][1].setText(f"{n} Einblendung{'en' if n != 1 else ''}, " +
                               (f"{todo} Bilder zu berechnen" if todo else "bereits berechnet"))
            r["ai"][1].setToolTip("Bereits berechnete Ausschnitte liegen im Zwischenspeicher und werden wiederverwendet.")
        self.btn_export.setEnabled(self.job is None)

    # ================================================================== ffmpeg-Läufe
    def run_steps(self, steps, on_ok, cleanup=None, title="Export"):
        self.player.pause()
        self.progress = QProgressDialog("", "Abbrechen", 0, 1000, self)
        self.progress.setWindowTitle(title)
        self.progress.setWindowModality(Qt.WindowModal)
        self.progress.setMinimumDuration(0)
        self.progress.setMinimumWidth(440)
        self.progress.setAutoClose(False)
        self.progress.setAutoReset(False)
        self.progress.canceled.connect(lambda: self.job and self.job.cancel())
        self._steps, self._prev_log, self._on_ok, self._cleanup = list(steps), "", on_ok, cleanup
        self.progress.show()
        self._next_step()

    def _next_step(self):
        if not self._steps:
            self.progress.close()
            self.job = None
            self.update_enabled()
            self.update_result()
            self._on_ok()
            return
        lbl, args, total = self._steps.pop(0)
        self._cur_label = lbl
        if callable(args):
            try:
                args = args(self._prev_log)
            except OSError as e:  # z. B. Temp-Datei im Zielordner nicht anlegbar
                self._step_done(False, str(e), False)
                return
        self.progress.setLabelText(lbl)
        self.progress.setValue(0)
        self.job = Job(args, total, self)
        self.job.progress.connect(lambda f: self.progress.setValue(int(f * 1000)))
        self.job.status.connect(lambda t, lbl=lbl: self.progress.setLabelText(f"{lbl}\n{t}"))
        self.job.done.connect(self._step_done)
        self.update_enabled()
        self.update_result()
        self.job.start()

    def _step_done(self, ok, log, canceled):
        job, self.job = self.job, None
        if job:
            job.deleteLater()
        if ok:
            self._prev_log = log
            self._next_step()
            return
        self.progress.close()
        if self._cleanup:
            self._cleanup()
        self.update_enabled()
        self.update_result()
        if canceled:
            self.status("Abgebrochen.")
            return
        what = getattr(self, "_cur_label", "").rstrip(" …") or "Verarbeitung"
        box = QMessageBox(QMessageBox.Warning, APP, f"Fehlgeschlagen: {what}", parent=self)
        box.setDetailedText(log[-8000:])
        box.exec()

    def export(self):
        if not self.info or self.job:
            return
        open_ = [m for m in self.marks if m.end is None and m.kind in ("region", "cut")]
        if open_:
            r = QMessageBox.question(self, APP, f"{len(open_)} Markierung(en) haben noch kein Ende und reichen bis "
                                                f"zum Schluss des Videos.\n\nTrotzdem exportieren?")
            if r != QMessageBox.Yes:
                return
        self.settings.setValue("loud", self.chk_loud.isChecked())
        self.settings.setValue("loud_target", self.loud.currentData())
        self.settings.setValue("exact", self.chk_exact.isChecked())
        try:  # vorab prüfen, ob es überhaupt etwas zu tun gibt
            self.current_plan()
        except ValueError as e:
            QMessageBox.information(self, APP, str(e))
            return
        base, ext = os.path.splitext(self.path)
        # Ohne Dialog-eigene Überschreib-Bestätigung: Die Bestätigung holen
        # wir selbst ein und merken uns die Identität genau dieser Datei.
        # Aus bloßer Existenz nach dem Dialog darf kein Überschreiben
        # abgeleitet werden – eine erst während/nach dem Dialog angelegte
        # Datei wäre sonst ohne Bestätigung verloren (SaveDialog-Race).
        out, _ = QFileDialog.getSaveFileName(self, "Bereinigtes Video speichern", base + "_bereinigt" + ext,
                                             f"Video (*{ext});;Alle Dateien (*)",
                                             options=QFileDialog.Option.DontConfirmOverwrite)
        if not out:
            return
        if os.path.normcase(os.path.abspath(out)) == os.path.normcase(os.path.abspath(self.path)):
            QMessageBox.warning(self, APP, "Bitte einen anderen Dateinamen als das Original wählen.")
            return
        # Identität vor der Rückfrage festhalten und danach NICHT neu
        # einlesen: Wird die Datei ersetzt, während die Rückfrage offen
        # ist, gilt die Bestätigung nur für die vorherige Datei –
        # commit() stellt die unbekannte neue Datei dann wieder her
        # bzw. erhält sie und weicht nummeriert aus (Dialog-Race).
        identity = media.file_identity(out)
        if identity is not None:
            r = QMessageBox.question(self, APP, f"Die Datei existiert bereits:\n{out}\n\n"
                                                "Überschreiben? Die bisherige Datei bleibt als "
                                                "Sicherung (_sicherung) erhalten.")
            if r != QMessageBox.Yes:
                return
        clips = self.ai_clips()
        try:
            plan = self.current_plan(out, self.tmpdir(), clips, overwrite=identity is not None,
                                     overwrite_identity=identity)
            steps = self.ai_steps(clips)
        except (ValueError, OSError) as e:
            QMessageBox.information(self, APP, str(e))
            return
        if plan.analysis:
            steps.append(("Lautstärke wird gemessen …", plan.analysis, plan.total))
        steps.append(("Video wird erstellt …" if plan.reencode else "Video wird geschrieben …",
                      lambda log: plan.final(media.parse_loudnorm(log)), plan.total))

        def done():
            try:
                actual = plan.commit()
            except OSError as e:
                plan.cleanup()
                note = f"\n\nDie bisherige Datei ist als Sicherung erhalten:\n{plan.backup}" if plan.backup else ""
                QMessageBox.warning(self, APP, f"Die Datei konnte nicht gespeichert werden.\n\n{e}{note}")
                return
            self.export_done(actual, plan.backup)

        self.run_steps(steps, done, plan.cleanup)

    def export_done(self, out, backup=None):
        self.status(f"Gespeichert: {out}")
        try:
            a, b = os.path.getsize(self.path), os.path.getsize(out)
            size = f"{megabytes(b)} (Original {megabytes(a)})"
        except OSError:
            size = ""
        if backup:
            size += f"\nBisherige Datei als Sicherung erhalten:\n{backup}"
        box = QMessageBox(QMessageBox.Information, APP, "Export fertig.", parent=self)
        box.setInformativeText(f"{out}\n{size}")
        b_show = box.addButton("Im Ordner zeigen", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is b_show:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(out)])

    def preview(self, method=None):
        if not self.info or self.job:
            return
        dur = self.info["dur"]
        m = self.mark_by_id(self.sel)
        if method and m and m.kind == "region" and m.method != method:
            self.set_method(m, method)
        if m and m.kind == "region":
            a = max(0.0, m.start - 1.0)
            e = m.end if m.end is not None else m.start + 5.0
            b = min(dur, e + 1.0, a + 12.0)
        else:
            a = self.now()
            b = min(dur, a + 6.0)
            a = max(0.0, min(a, b - 6.0))
        self.preview_n += 1
        before = os.path.join(self.tmpdir(), f"vorher_{self.preview_n}.mp4")
        after = os.path.join(self.tmpdir(), f"nachher_{self.preview_n}.mp4")
        clips = self.ai_clips((a, b))
        try:
            args = media.plan_preview(self.path, before, after, self.info, self.marks, self.default_method(),
                                      self.scale(), a, b, clips)
            steps = self.ai_steps(clips)
        except (ValueError, OSError) as e:
            QMessageBox.information(self, APP, f"{e}\n\nTipp: Einblendung auswählen, dann Vorschau.")
            return
        if self.preview_dlg:
            self.preview_dlg.release()
        shown = (m.method or self.default_method()) if m and m.kind == "region" else self.default_method()
        self.run_steps(steps + [("Vorschau wird gerendert …", args, b - a)],
                       lambda: self.show_preview(before, after, a, b, shown), title="Vorschau")

    def show_preview(self, before, after, a, b, method):
        if not self.preview_dlg:
            self.preview_dlg = PreviewDialog(self, self.vol.value() / 100, self.methods())
            self.preview_dlg.rerender.connect(self.preview)
        self.preview_dlg.set_method(method)
        self.preview_dlg.audio.setVolume(self.vol.value() / 100)
        self.preview_dlg.show_files(before, after, a, b)
        self.preview_dlg.show()
        self.preview_dlg.raise_()

    def closeEvent(self, ev):
        if self.job:
            if QMessageBox.question(self, APP, "ffmpeg läuft noch. Abbrechen und beenden?") != QMessageBox.Yes:
                ev.ignore()
                return
            self.job.cancel()
            self.job.proc.waitForFinished(3000)
        self.loader.gen += 1
        self.save_project()
        self.settings.setValue("geometry", self.saveGeometry())
        if self.preview_dlg:
            self.preview_dlg.release()
        self.player.stop()
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
        ev.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    theme.apply(app)
    icon = resource(os.path.join("assets", "videoputzer.ico"))
    if os.path.exists(icon):
        app.setWindowIcon(QIcon(icon))
    if not media.FFMPEG or not media.FFPROBE:
        QMessageBox.critical(None, APP, "ffmpeg wurde nicht gefunden.\n\nInstallation: winget install Gyan.FFmpeg\n"
                                        "oder ffmpeg.exe und ffprobe.exe neben Videoputzer.exe legen.")
        return 1
    w = MainWindow()
    w.show()
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        w.open_file(sys.argv[1])
    return app.exec()
