"""Dialoge: Markierung bearbeiten, Vorschau, Hilfe, Batch, Overlay-Suche, Bibliothek."""
from PySide6.QtCore import Qt, QUrl, Signal, QRectF, QSizeF
from PySide6.QtGui import QBrush, QColor
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QDialogButtonBox, QPushButton, QSpinBox, QLabel,
    QTextBrowser, QComboBox, QButtonGroup, QMessageBox, QWidget, QGraphicsView, QGraphicsScene,
    QListWidget, QListWidgetItem, QProgressBar, QFileDialog,
)

from .media import KIND_LABEL, fmt_time
from .widgets import TimeSpin, Switch


class PlainVideoView(QGraphicsView):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QBrush(QColor(0, 0, 0)))
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.video = QGraphicsVideoItem()
        self.scene().addItem(self.video)
        self.video.nativeSizeChanged.connect(self._sized)

    def _sized(self, size):
        if not size.isEmpty():
            self.video.setSize(QSizeF(size))
            self.scene().setSceneRect(QRectF(0, 0, size.width(), size.height()))
            self.fitInView(self.scene().sceneRect(), Qt.KeepAspectRatio)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if not self.scene().sceneRect().isEmpty():
            self.fitInView(self.scene().sceneRect(), Qt.KeepAspectRatio)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.clicked.emit()



class EditMarkDialog(QDialog):
    def __init__(self, parent, mark, info, scale, now):
        super().__init__(parent)
        self.setWindowTitle(f"{KIND_LABEL[mark.kind]} bearbeiten")
        self.mark, self.info, self.scale = mark, info, scale
        lay = QVBoxLayout(self)
        form = QFormLayout()
        lay.addLayout(form)
        dur, fps = info["dur"], info["fps"]
        self.start = self.end = None
        if mark.kind != "crop":
            if mark.kind != "intro":
                self.start = TimeSpin(dur, fps)
                self.start.setValue(mark.start)
                form.addRow("Start", self._with_now(self.start, now))
            if mark.kind != "outro":
                self.end = TimeSpin(dur, fps)
                self.end.setValue(mark.end if mark.end is not None else max(now, mark.start + 1.0))
                form.addRow("Ende", self._with_now(self.end, now))
        self.px = []
        if mark.kind in ("region", "crop") and mark.rect:
            sx, sy = scale
            x, y, w, h = mark.rect
            vals = (round(x * sx), round(y * sy), round(w * sx), round(h * sy))
            for label, v, mx in (("X", vals[0], info["w"]), ("Y", vals[1], info["h"]),
                                 ("Breite", vals[2], info["w"]), ("Höhe", vals[3], info["h"])):
                sb = QSpinBox()
                sb.setRange(0, mx)
                sb.setSuffix(" px")
                sb.setValue(int(v))
                form.addRow(label, sb)
                self.px.append(sb)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        bb.accepted.connect(self.check)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _with_now(self, spin, now):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(spin, 1)
        b = QPushButton("Aktuelle Position")
        b.setToolTip(f"Auf {fmt_time(now, ms=True)} setzen")
        b.clicked.connect(lambda: spin.setValue(now))
        h.addWidget(b)
        return w

    def values(self):
        start = self.start.value() if self.start else self.mark.start
        end = self.end.value() if self.end else self.mark.end
        rect = self.mark.rect
        if self.px:
            sx, sy = self.scale
            x, y, w, h = (sb.value() for sb in self.px)
            W, H = self.info["w"], self.info["h"]
            x, y = min(x, W - 4), min(y, H - 4)
            w, h = max(4, min(w, W - x)), max(4, min(h, H - y))
            rect = [x / sx, y / sy, w / sx, h / sy]
        return start, end, rect

    def check(self):
        start, end, _ = self.values()
        if end is not None and end - start < 0.04:
            QMessageBox.warning(self, self.windowTitle(), "Das Ende muss nach dem Start liegen.")
            return
        self.accept()


class PreviewDialog(QDialog):
    rerender = Signal(str)

    def __init__(self, parent, volume, methods):
        super().__init__(parent)
        self.setWindowTitle("Vorschau")
        self.resize(960, 640)
        self.files = {}
        lay = QVBoxLayout(self)
        self.view = PlainVideoView()
        self.view.setMinimumHeight(300)
        lay.addWidget(self.view, 1)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(volume)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.view.video)
        self.view.clicked.connect(self.toggle)
        self._resume = None
        self.player.mediaStatusChanged.connect(self._status)
        self.player.setLoops(QMediaPlayer.Infinite)

        row = QHBoxLayout()
        self.group = QButtonGroup(self)
        self.btn_before = QPushButton("Vorher")
        self.btn_after = QPushButton("Nachher")
        for i, b in enumerate((self.btn_before, self.btn_after)):
            b.setCheckable(True)
            b.setMinimumWidth(90)
            b.setStyleSheet("QPushButton:checked { background: palette(highlight); color: palette(highlighted-text); }")
            self.group.addButton(b, i)
            row.addWidget(b)
        self.btn_after.setChecked(True)
        self.group.idClicked.connect(self.switch)
        self.btn_play = QPushButton("Pause")
        self.btn_play.clicked.connect(self.toggle)
        row.addWidget(self.btn_play)
        self.lbl = QLabel()
        row.addWidget(self.lbl)
        row.addStretch()
        row.addWidget(QLabel("Entfernen durch"))
        self.method = QComboBox()
        self.set_methods(methods)
        row.addWidget(self.method)
        self.btn_render = QPushButton("Neu rendern")
        self.btn_render.clicked.connect(lambda: self.rerender.emit(self.method.currentData()))
        row.addWidget(self.btn_render)
        lay.addLayout(row)
        self.player.playbackStateChanged.connect(
            lambda s: self.btn_play.setText("Pause" if s == QMediaPlayer.PlayingState else "Abspielen"))

    def set_methods(self, methods):
        cur = self.method.currentData()
        self.method.blockSignals(True)
        self.method.clear()
        for k, t, tip in methods:
            self.method.addItem(t, k)
            self.method.setItemData(self.method.count() - 1, tip, Qt.ToolTipRole)
        if cur:
            self.set_method(cur)
        self.method.blockSignals(False)

    def set_method(self, key):
        self.method.setCurrentIndex(max(0, self.method.findData(key)))

    def show_files(self, before, after, a, b):
        self.files = {0: before, 1: after}
        self.lbl.setText(f"{fmt_time(a)} – {fmt_time(b)}")
        self.player.setSource(QUrl.fromLocalFile(self.files[self.group.checkedId()]))
        self.player.play()

    def switch(self, idx):
        if idx not in self.files:
            return
        self._resume = (self.player.position(), self.player.playbackState() == QMediaPlayer.PlayingState)
        self.player.setSource(QUrl.fromLocalFile(self.files[idx]))

    def _status(self, st):
        if self._resume and st in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            pos, playing = self._resume
            self._resume = None
            self.player.setPosition(pos)
            if playing:
                self.player.play()
            else:
                self.player.pause()

    def toggle(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def release(self):
        self.player.stop()
        self.player.setSource(QUrl())

    def closeEvent(self, ev):
        self.release()
        super().closeEvent(ev)

    def reject(self):
        self.release()
        super().reject()


HELP_HTML = """
<p>Links wählst du das Werkzeug: <b>Einblendung</b> (R), <b>Schneiden</b> (X) oder <b>Zuschneiden</b> (C).
Unter dem Video stehen dann nur die passenden Aktionen.</p>
<h3>Einblendungen entfernen</h3>
<ol>
<li>Video abspielen. Taucht eine Einblendung auf: <b>Klick ins Video</b> oder <b>Leertaste</b> (Pause).</li>
<li>Mit der Maus ein <b>Rechteck</b> über die Einblendung ziehen – gern schon außerhalb des Bildes beginnen,
dann ist der Rand sicher mit drin.</li>
<li>Weiter abspielen. Sobald sie verschwunden ist: <b>E</b> drücken.</li>
</ol>
<p>Pro Einblendung lässt sich in ihrer Karte rechts wählen, wie sie entfernt wird: <b>Retusche</b> füllt aus der
Umgebung auf, <b>Unschärfe</b> macht unscharf, <b>Schwarz</b> legt einen Balken darüber. Vor und nach jeder
Einblendung wird automatisch ein Sicherheitsrand von 0,3 s mitbehandelt.</p>
<p><b>KI</b> erscheint als vierte Art, wenn das Plugin <i>KI-Retusche (ProPainter)</i> installiert und aktiv ist (Puzzle-Symbol oben rechts). Die KI übernimmt verdeckte Bildteile aus den Bildern davor und danach – ideal für Logos und Banner über bewegtem Bild, aber deutlich langsamer. Berechnete Stellen werden zwischengespeichert, Vorschau und Export rechnen dieselbe Stelle also nicht doppelt. <b>KI schnell</b> (Plugin <i>LaMa</i>) füllt jedes Bild einzeln – deutlich schneller, bei bewegtem Hintergrund aber weniger ruhig.</p>
<p><b>Vorschau</b> (P) rendert ein paar Sekunden um die ausgewählte Einblendung zum Vorher/Nachher-Vergleich.</p>
<p><b>Einblendungen suchen</b> durchsucht das Video ohne KI nach weiteren statischen, kontrastreichen
Bereichen (Logos, Wasserzeichen, Banner) und schlägt sie als Markierungen vor. Du entscheidest pro
Vorschlag, ob er übernommen wird. Bei ruhigem Hintergrund findet die Suche bewusst nichts.</p>
<h3>Bibliothek</h3>
<p>Rechts unter <b>Bibliothek</b> lassen sich weitere Videos ins Projekt laden. Per Doppelklick stellst du
In- und Out-Punkt ein, <b>An Position einfügen</b> schneidet den Clip an der Abspielposition in die
Timeline. Beim Export wird er auf Format und Bildrate des Hauptvideos normalisiert.</p>
<h3>Batch-Lautstärke</h3>
<p><b>Batch-Lautstärke</b> oben normalisiert mehrere Videos nacheinander auf eine Ziel-Lautheit
(EBU R128, ohne KI). Das Bild wird verlustfrei kopiert, die Ausgaben landen mit Suffix
„_normalisiert“ im Zielordner.</p>
<h3>Schneiden</h3>
<ul>
<li><b>I</b>: Intro endet hier (alles davor fällt weg)</li>
<li><b>O</b>: Outro beginnt hier (alles danach fällt weg)</li>
<li><b>X</b>: Stück entfernen – einmal am Anfang, einmal am Ende drücken</li>
</ul>
<h3>Zuschneiden</h3>
<p>Die Kanten des blauen Rahmens nach innen ziehen – alles außerhalb wird abgeschnitten.
<b>Ränder erkennen</b> (A) findet schwarze Balken automatisch.</p>
<h3>Markierungen</h3>
<p>Ein Klick auf eine Karte rechts klappt sie auf: Name, Start und Ende (mit Knöpfen für „auf Abspielposition
setzen“ und „hinspringen“), Entfernungsart, Löschen. <b>Doppelklick</b> auf eine Markierung im Video oder in der
Zeitleiste öffnet die genauen Werte.</p>
<h3>Zeitleiste</h3>
<ul>
<li>Spuren: Vorschaubilder, Einblendungen (orange), Schnitte (rot), Ton.</li>
<li><b>Mausrad</b>: zoomen, <b>Umschalt + Mausrad</b>: verschieben</li>
<li>Kanten der Balken und roten Bereiche lassen sich ziehen; nahe der Abspielposition rasten sie ein.</li>
<li>Gelbe Striche am Lineal zeigen Keyframes – dort wird beim verlustfreien Schneiden geschnitten.</li>
</ul>
<h3>Tasten</h3>
<table cellpadding="3">
<tr><td><b>Leertaste</b> / Klick ins Video</td><td>Abspielen / Pause</td></tr>
<tr><td><b>← / →</b></td><td>Ein Bild zurück / vor (gedrückt halten spult)</td></tr>
<tr><td><b>Umschalt + ← / →</b></td><td>5 Sekunden zurück / vor</td></tr>
<tr><td><b>R / X / C</b></td><td>Werkzeug Einblendung / Schneiden / Zuschneiden</td></tr>
<tr><td><b>E</b></td><td>Ende der offenen Einblendung setzen</td></tr>
<tr><td><b>I / O</b></td><td>Intro endet / Outro beginnt</td></tr>
<tr><td><b>A</b></td><td>Schwarze Ränder erkennen</td></tr>
<tr><td><b>P</b></td><td>Vorschau rendern</td></tr>
<tr><td><b>+ / −</b></td><td>Zeitleiste zoomen</td></tr>
<tr><td><b>Strg + Z / Strg + Y</b></td><td>Rückgängig / Wiederholen</td></tr>
<tr><td><b>Entf</b></td><td>Ausgewählte Markierung löschen</td></tr>
<tr><td><b>Esc</b></td><td>Auswahl aufheben</td></tr>
<tr><td><b>Strg + O / Strg + S</b></td><td>Video öffnen / Exportieren</td></tr>
</table>
<h3>Export</h3>
<ul>
<li>Nur Schnitte (Intro, Outro, Stücke) und Lautstärke: Das Bild wird <b>verlustfrei kopiert</b>.
Geschnitten wird dann am nächstgelegenen Keyframe.</li>
<li><b>Bildgenau schneiden</b>, Einblendungen oder Zuschnitt: Das Video wird mit <b>demselben Codec und derselben
Bitrate</b> wie das Original neu kodiert. Die Dateigröße bleibt damit etwa gleich.</li>
<li>Der Bereich <b>Ergebnis</b> zeigt vorab Länge, Art der Verarbeitung und geschätzte Dateigröße.</li>
</ul>
<p>Markierungen werden automatisch gespeichert und beim erneuten Öffnen desselben Videos wiederhergestellt.</p>
"""


class HelpDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Hilfe")
        self.resize(600, 700)
        lay = QVBoxLayout(self)
        tb = QTextBrowser()
        tb.setHtml(HELP_HTML)
        lay.addWidget(tb)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Schließen")
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class BatchLoudnormDialog(QDialog):
    """Mehrere Videos auf eine Ziel-Lautheit normalisieren (ohne KI)."""

    def __init__(self, parent, loudness, target, start_dir, video_filter):
        super().__init__(parent)
        self.setWindowTitle("Batch: Lautstärke normalisieren")
        self.resize(640, 520)
        self.video_filter = video_filter
        self.paths = []
        self.items = []
        self.job = None
        self._queue = []
        self._steps = []
        self._current = None
        self._results = []
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Videos auswählen – die Lautheit wird zweistufig gemessen und auf den "
                             "Zielwert gebracht. Das Bild wird verlustfrei kopiert, nur der Ton neu kodiert."))
        self.list = QListWidget()
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        b_add = QPushButton("Videos hinzufügen …")
        b_add.clicked.connect(self._add)
        b_del = QPushButton("Ausgewählte entfernen")
        b_del.clicked.connect(self._remove)
        row.addWidget(b_add)
        row.addWidget(b_del)
        row.addStretch()
        lay.addLayout(row)
        form = QFormLayout()
        self.target = QComboBox()
        for val, text in loudness:
            self.target.addItem(text, val)
        self.target.setCurrentIndex(max(0, self.target.findData(target)))
        form.addRow("Ziel-Lautheit", self.target)
        out_row = QWidget()
        oh = QHBoxLayout(out_row)
        oh.setContentsMargins(0, 0, 0, 0)
        self.outdir = QLabel(start_dir)
        self.outdir.setWordWrap(True)
        b_out = QPushButton("Zielordner …")
        b_out.clicked.connect(self._pick_outdir)
        oh.addWidget(self.outdir, 1)
        oh.addWidget(b_out)
        form.addRow("Zielordner", out_row)
        lay.addLayout(form)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)
        self.status = QLabel("Noch keine Videos ausgewählt.")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        bb = QDialogButtonBox()
        self.btn_start = bb.addButton("Normalisieren", QDialogButtonBox.AcceptRole)
        self.btn_start.setEnabled(False)
        self.btn_close = bb.addButton("Schließen", QDialogButtonBox.RejectRole)
        self.btn_start.clicked.connect(self._start)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _add(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Videos für Batch auswählen",
                                                self.outdir.text(), self.video_filter)
        for p in paths:
            if p not in self.paths:
                self.paths.append(p)
                self.list.addItem(p)
        self._refresh()

    def _remove(self):
        for item in self.list.selectedItems():
            self.paths.remove(item.text())
            self.list.takeItem(self.list.row(item))
        self._refresh()

    def _pick_outdir(self):
        d = QFileDialog.getExistingDirectory(self, "Zielordner wählen", self.outdir.text())
        if d:
            self.outdir.setText(d)

    def _refresh(self, status=True):
        """Button-State aktualisieren; status=False lässt einen gesetzten
        Abschluss-/Abbruchbericht stehen statt ihn zu überschreiben."""
        self.btn_start.setEnabled(bool(self.paths) and self.job is None)
        if status:
            self.status.setText(f"{len(self.paths)} Video(s) ausgewählt. Ausgabe mit Suffix „_normalisiert“."
                                if self.paths else "Noch keine Videos ausgewählt.")

    def _start(self):
        from . import batch
        self.items = batch.plan_batch(self.paths, self.outdir.text(), self.target.currentData())
        self._queue = []
        self._results = []
        for item in self.items:
            if item.skip:
                self._results.append(f"{item.name}: übersprungen ({item.skip})")
            else:
                self._queue.append(item)
        if not self._queue:
            self.status.setText("\n".join(self._results) or "Nichts zu tun.")
            return
        self.btn_start.setEnabled(False)
        self.progress.setVisible(True)
        self._next()

    def _next(self):
        from . import batch
        from .jobs import Job
        if not self._queue:
            self.job = None
            self.progress.setVisible(False)
            self.status.setText("Fertig.\n" + "\n".join(self._results))
            self._refresh(status=False)
            return
        item = self._queue.pop(0)
        self._current = item
        self._steps = batch.steps_for(item)
        self._step()

    def _step(self):
        from . import batch
        from .jobs import Job
        if not self._steps:
            try:
                batch.commit(self._current)  # Temp-Datei ohne Überschreiben ans Ziel
            except OSError as e:
                batch.discard(self._current)
                self._results.append(f"{self._current.name}: FEHLER ({e})")
            else:
                self._results.append(f"{self._current.name}: fertig → {self._current.out}")
            self._next()
            return
        label, args, total = self._steps.pop(0)
        if callable(args):
            try:
                args = args(self._prev_log)
            except OSError as e:  # z. B. Temp-Datei im Zielordner nicht anlegbar
                batch.discard(self._current)
                self._results.append(f"{self._current.name}: FEHLER ({e})")
                self._steps = []
                self._next()
                return
        self.status.setText(label)
        self.progress.setValue(0)
        self.job = Job(args, total, self)
        self.job.progress.connect(lambda f: self.progress.setValue(int(f * 1000)))
        self.job.done.connect(self._step_done)
        self.job.start()

    def _step_done(self, ok, log, canceled):
        from . import batch
        self.job = None
        if canceled:
            batch.discard(self._current)
            self._queue, self._steps = [], []
            self.status.setText("Abgebrochen.")
            self.progress.setVisible(False)
            self._refresh(status=False)
            return
        if not ok:
            batch.discard(self._current)
            self._results.append(f"{self._current.name}: FEHLER")
            self._steps = []
            self._next()
            return
        self._prev_log = log
        self._step()

    def _stop(self):
        """Queue leeren und laufenden Job abbrechen (alle Schließwege)."""
        self._queue, self._steps = [], []
        if self.job:
            self.job.cancel()

    def reject(self):
        # Escape, Schließen-Button und Fenster-X landen hier bzw. in
        # closeEvent – der Job darf nicht unsichtbar weiterlaufen.
        self._stop()
        super().reject()

    def closeEvent(self, ev):
        self._stop()
        super().closeEvent(ev)


class OverlayCandidatesDialog(QDialog):
    """Vorschläge der Overlay-Suche (ohne KI) übernehmen oder verwerfen."""

    def __init__(self, parent, candidates):
        super().__init__(parent)
        self.setWindowTitle("Gefundene Einblendungen")
        self.resize(560, 420)
        self.candidates = candidates
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Statische, kontrastreiche Bereiche über bewegtem Bild – ohne KI gefunden. "
                             "Bitte prüfen: Übernommene Vorschläge werden normale Einblendungs-Markierungen."))
        self.list = QListWidget()
        for c in candidates:
            x, y, w, h = c.rect
            item = QListWidgetItem(f"{fmt_time(c.start)} – {fmt_time(c.end)}   ·   {w}×{h} ab {x}, {y}"
                                   f"   ·   Sicherheit {int(c.score * 100)} %")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            self.list.addItem(item)
        lay.addWidget(self.list, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Ausgewählte übernehmen")
        bb.button(QDialogButtonBox.Cancel).setText("Verwerfen")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def selected(self):
        return [c for i, c in enumerate(self.candidates)
                if self.list.item(i).checkState() == Qt.Checked]


class LibraryClipDialog(QDialog):
    """In-/Out-Punkt und Einfügeposition eines Bibliotheks-Clips (vorbefüllt)."""

    def __init__(self, parent, clip, clip_info, main_dur, main_fps, now):
        super().__init__(parent)
        self.setWindowTitle(f"Bibliotheks-Clip: {clip.display}")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        lay.addLayout(form)
        fps = clip_info["fps"] or 25.0
        self.start = TimeSpin(clip_info["dur"], fps)
        self.start.setValue(clip.start)
        form.addRow("Clip-Start (In)", self.start)
        self.end = TimeSpin(clip_info["dur"], fps)
        self.end.setValue(clip.end if clip.end is not None else clip_info["dur"])
        form.addRow("Clip-Ende (Out)", self.end)
        self.inserted = Switch("In die Timeline einfügen")
        self.inserted.setChecked(clip.at is not None)
        form.addRow("", self.inserted)
        self.at = TimeSpin(main_dur, main_fps)
        self.at.setValue(clip.at if clip.at is not None else now)
        self.at.setEnabled(self.inserted.isChecked())
        self.inserted.toggled.connect(self.at.setEnabled)
        form.addRow("Einfügen bei (Hauptvideo)", self.at)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        bb.accepted.connect(self._check)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _check(self):
        if self.end.value() - self.start.value() < 0.04:
            QMessageBox.warning(self, self.windowTitle(), "Das Clip-Ende muss nach dem Clip-Start liegen.")
            return
        self.accept()

    def values(self):
        return self.start.value(), self.end.value(), (self.at.value() if self.inserted.isChecked() else None)
