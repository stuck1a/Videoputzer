"""Dialog „Plugins“: installieren, aktivieren, entfernen, Speicherort und Zwischenspeicher."""
import os
import subprocess
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame, QProgressBar, QFileDialog, QMessageBox,
    QDialogButtonBox, QPlainTextEdit,
)

from . import plugins, theme
from .jobs import Job
from .widgets import Switch


def _mb(n):
    return f"{n / 1e9:.1f} GB".replace(".", ",") if n >= 1e9 else f"{n / 1e6:.0f} MB"


class PluginCard(QFrame):
    def __init__(self, dlg, m):
        super().__init__()
        self.dlg, self.m, self.pid = dlg, m, m["id"]
        self.setObjectName("card")
        self.setProperty("selected", "true")
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(8)
        top = QHBoxLayout()
        title = QLabel(f"{m['name']}  <span style='color:{theme.MUTED}; font-weight:400'>{m['version']}</span>")
        title.setObjectName("title")
        top.addWidget(title, 1)
        self.state = QLabel()
        top.addWidget(self.state)
        v.addLayout(top)
        d = QLabel(m["description"])
        d.setWordWrap(True)
        v.addWidget(d)
        meta = QLabel(f"Download: {m['download_size']}<br>Voraussetzung: {m['requires']}<br>Lizenz: {m['license']}<br>"
                      f"<a href='{m['homepage']}' style='color:{theme.LINK}'>{m['homepage']}</a>")
        meta.setObjectName("muted")
        meta.setWordWrap(True)
        meta.setOpenExternalLinks(True)
        meta.setTextFormat(Qt.RichText)
        v.addWidget(meta)
        self.where = QLabel()
        self.where.setObjectName("muted")
        self.where.setWordWrap(True)
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.where)
        # Fortschritt
        self.step = QLabel()
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.detail = QLabel()
        self.detail.setObjectName("muted")
        for w in (self.step, self.bar, self.detail):
            v.addWidget(w)
        # Aktionen
        row = QHBoxLayout()
        self.sw = Switch("Aktiv")
        self.sw.setToolTip("Entfernungsart in der App anbieten")
        self.sw.toggled.connect(lambda on: (self.dlg.mgr.set_enabled(self.pid, on), self.dlg.changed()))
        row.addWidget(self.sw)
        row.addStretch()
        self.b_log = QPushButton("Protokoll")
        self.b_log.setToolTip("Installationsprotokoll anzeigen")
        self.b_log.clicked.connect(self.show_log)
        self.b_remove = QPushButton("Entfernen …")
        self.b_remove.setObjectName("danger")
        self.b_remove.clicked.connect(self.remove)
        self.b_install = QPushButton("Installieren …")
        self.b_install.setObjectName("primary")
        self.b_install.setMinimumWidth(170)
        self.b_install.clicked.connect(self.install)
        self.b_cancel = QPushButton("Abbrechen")
        self.b_cancel.clicked.connect(self.cancel)
        for b in (self.b_log, self.b_remove, self.b_install, self.b_cancel):
            b.setFocusPolicy(Qt.NoFocus)
            row.addWidget(b)
        v.addLayout(row)
        self.job, self.steps, self.log = None, [], ""
        self.update_state()

    # ----- Anzeige
    def busy(self):
        return self.job is not None

    def update_state(self):
        mgr, pid = self.dlg.mgr, self.pid
        inst, busy = mgr.is_installed(pid), self.busy()
        upd = inst and mgr.needs_update(pid)
        if busy:
            txt, col = "Wird installiert …", theme.LINK
        elif upd:
            txt, col = "Update verfügbar", "#ffb74d"
        elif inst:
            txt, col = ("Aktiv" if mgr.is_enabled(pid) else "Deaktiviert"), ("#81c784" if mgr.is_enabled(pid) else theme.MUTED)
        else:
            txt, col = "Nicht installiert", theme.MUTED
        self.state.setText(f"<span style='color:{col}'>{txt}</span>")
        info = mgr.installed_info(pid) if inst else None
        if info:
            gpu = f", {info['gpu']}" if info.get("gpu") else ", ohne CUDA"
            self.where.setText(f"Installiert am {info.get('installed', '?')} in {mgr.dir(pid)}\n"
                               f"PyTorch {info.get('torch', '?')}{gpu}")
        else:
            self.where.setText(f"Ziel: {mgr.dir(pid)}")
        for w in (self.step, self.bar, self.detail):
            w.setVisible(busy)
        self.sw.blockSignals(True)
        self.sw.setChecked(mgr.is_enabled(pid))
        self.sw.blockSignals(False)
        self.sw.setVisible(inst and not busy)
        self.b_install.setVisible(not busy and (not inst or upd))
        self.b_install.setText("Aktualisieren …" if upd else "Installieren …")
        self.b_remove.setVisible(not busy and os.path.isdir(mgr.dir(pid)))
        self.b_log.setVisible(not busy and os.path.isfile(mgr.log_path(pid)))
        self.b_cancel.setVisible(busy)

    # ----- Installation
    def install(self):
        mgr, m = self.dlg.mgr, self.m
        if not plugins.find_uv():
            QMessageBox.warning(self, "Plugins", "uv wurde nicht gefunden. Installation: winget install astral-sh.uv")
            return
        r = QMessageBox.question(
            self, m["name"],
            f"{m['name']} installieren?\n\nZiel: {mgr.dir(self.pid)}\nDownload: {m['download_size']}\n"
            f"Lizenz: {m['license']}\n\nDie Installation läuft im Hintergrund und kann einige Minuten dauern.")
        if r != QMessageBox.Yes:
            return
        try:
            self.steps = mgr.prepare_install(self.pid)
        except OSError as e:
            QMessageBox.warning(self, "Plugins", f"Der Ordner kann nicht angelegt werden:\n{e}")
            return
        self.total = len(self.steps)
        self.log = f"=== Installation {m['name']} {m['version']} – {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        self.dlg.set_busy(True)
        self._next()

    def _next(self):
        if not self.steps:
            self._finish(True, "")
            return
        label, args = self.steps.pop(0)
        n = self.total - len(self.steps)
        self.step.setText(f"Schritt {n} von {self.total}: {label}")
        self.detail.setText("")
        self.bar.setValue(int((n - 1) / self.total * 1000))
        self.log += f"\n--- {label}\n$ {subprocess.list2cmdline(args)}\n"
        self.job = Job(args, 0, self, keep_stdout=True)
        self.job.progress.connect(lambda f, n=n: self.bar.setValue(int((n - 1 + f) / self.total * 1000)))
        self.job.status.connect(self.detail.setText)
        self.job.done.connect(self._done)
        self.update_state()
        self.job.start()

    def _done(self, ok, log, canceled):
        self.log += log
        self.job = None
        if ok:
            self._next()
        else:
            self._finish(False, "Abgebrochen." if canceled else log[-3000:])

    def _finish(self, ok, err):
        self.job = None
        self.log += "\n=== " + ("Erfolgreich" if ok else "Fehlgeschlagen") + "\n"
        try:
            with open(self.dlg.mgr.log_path(self.pid), "a", encoding="utf-8") as f:
                f.write(self.log)
        except OSError:
            pass
        self.dlg.set_busy(False)
        self.update_state()
        self.dlg.changed()
        if ok:
            self.dlg.mgr.set_enabled(self.pid, True)
            self.update_state()
        elif err != "Abgebrochen.":
            box = QMessageBox(QMessageBox.Warning, "Plugins", "Die Installation ist fehlgeschlagen.", parent=self)
            box.setDetailedText(err)
            box.exec()

    def cancel(self):
        if self.job:
            self.steps = []
            self.job.cancel()

    def remove(self):
        mgr = self.dlg.mgr
        r = QMessageBox.question(self, self.m["name"],
                                 f"{self.m['name']} entfernen?\n\nDer Ordner {mgr.dir(self.pid)} wird mitsamt "
                                 f"Python-Umgebung und Modellen gelöscht. Das lässt sich nicht rückgängig machen.")
        if r != QMessageBox.Yes:
            return
        try:
            mgr.uninstall(self.pid)
        except OSError as e:
            QMessageBox.warning(self, "Plugins", f"Nicht alles konnte gelöscht werden:\n{e}")
        self.update_state()
        self.dlg.changed()

    def show_log(self):
        try:
            with open(self.dlg.mgr.log_path(self.pid), encoding="utf-8") as f:
                text = f.read()
        except OSError:
            return
        d = QDialog(self)
        d.setWindowTitle(f"Protokoll – {self.m['name']}")
        d.resize(820, 560)
        lay = QVBoxLayout(d)
        t = QPlainTextEdit(text[-300000:])
        t.setReadOnly(True)
        t.setStyleSheet("font-family: Consolas; font-size: 8.5pt;")
        lay.addWidget(t)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Schließen")
        bb.rejected.connect(d.reject)
        lay.addWidget(bb)
        t.moveCursor(t.textCursor().End)
        d.exec()


class PluginDialog(QDialog):
    def __init__(self, parent, mgr, on_change):
        super().__init__(parent)
        self.mgr, self.on_change = mgr, on_change
        self.setWindowTitle("Plugins")
        self.resize(720, 560)
        v = QVBoxLayout(self)
        v.setSpacing(12)
        row = QHBoxLayout()
        self.lbl_root = QLabel()
        self.lbl_root.setObjectName("muted")
        self.lbl_root.setWordWrap(True)
        row.addWidget(self.lbl_root, 1)
        self.b_root = QPushButton("Ändern …")
        self.b_root.setToolTip("Ordner für Plugins, ihre Python-Umgebungen und den Zwischenspeicher")
        self.b_root.clicked.connect(self.change_root)
        row.addWidget(self.b_root)
        v.addLayout(row)
        self.cards = [PluginCard(self, m) for m in mgr.catalog.values()]
        for c in self.cards:
            v.addWidget(c)
        if not self.cards:
            v.addWidget(QLabel("Keine Plugins verfügbar."))
        v.addStretch()
        crow = QHBoxLayout()
        self.lbl_cache = QLabel()
        self.lbl_cache.setObjectName("muted")
        self.lbl_cache.setToolTip("Bereits berechnete KI-Ausschnitte; Vorschau und Export nutzen sie erneut.")
        crow.addWidget(self.lbl_cache, 1)
        self.b_cache = QPushButton("Zwischenspeicher leeren")
        self.b_cache.clicked.connect(self.clear_cache)
        crow.addWidget(self.b_cache)
        v.addLayout(crow)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Schließen")
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.update_info()

    def update_info(self):
        self.lbl_root.setText(f"Speicherort: {self.mgr.root()}")
        size = self.mgr.cache_size()
        self.lbl_cache.setText(f"Zwischenspeicher: {_mb(size)}" if size else "Zwischenspeicher: leer")
        self.b_cache.setEnabled(size > 0 and not self.any_busy())

    def any_busy(self):
        return any(c.busy() for c in self.cards)

    def set_busy(self, on):
        self.b_root.setEnabled(not on)
        self.update_info()

    def changed(self):
        self.update_info()
        self.on_change()

    def change_root(self):
        path = QFileDialog.getExistingDirectory(self, "Speicherort für Plugins", self.mgr.root())
        if not path:
            return
        path = os.path.normpath(path)
        if any(self.mgr.is_installed(pid) for pid in self.mgr.catalog):
            r = QMessageBox.question(self, "Plugins", "Bereits installierte Plugins bleiben am bisherigen Ort und "
                                                      "werden dann nicht mehr verwendet. Speicherort trotzdem ändern?")
            if r != QMessageBox.Yes:
                return
        self.mgr.set_root(path)
        for c in self.cards:
            c.update_state()
        self.changed()

    def clear_cache(self):
        self.mgr.clear_cache()
        self.update_info()

    def reject(self):
        if self.any_busy():
            r = QMessageBox.question(self, "Plugins", "Eine Installation läuft noch. Abbrechen und schließen?")
            if r != QMessageBox.Yes:
                return
            for c in self.cards:
                c.cancel()
        super().reject()
