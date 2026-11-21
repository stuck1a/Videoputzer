"""Installiert ein Plugin ohne Oberfläche über denselben Ablauf wie der Plugin-Dialog.
Aufruf: python tests/install_plugin.py [plugin-id]"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from PySide6.QtCore import QCoreApplication, QSettings  # noqa: E402
from vp import plugins  # noqa: E402
from vp.jobs import Job  # noqa: E402

pid = sys.argv[1] if len(sys.argv) > 1 else "propainter"
app = QCoreApplication(sys.argv)
mgr = plugins.Manager(QSettings("Videoputzer", "Videoputzer"))
steps = mgr.prepare_install(pid)
log = [f"=== Installation {pid} (Skript) – {time.strftime('%Y-%m-%d %H:%M:%S')}\n"]
print("Ziel:", mgr.dir(pid), flush=True)


def run_next():
    if not steps:
        finish(True)
        return
    label, args = steps.pop(0)
    print(f"--- {label}", flush=True)
    log.append(f"\n--- {label}\n$ {subprocess.list2cmdline(args)}\n")
    job = Job(args, 0, app, keep_stdout=True)
    job.status.connect(lambda t: print("   ", t, flush=True))
    job.done.connect(lambda ok, text, c: (log.append(text), run_next() if ok else finish(False, text)))
    job.start()


def finish(ok, err=""):
    log.append("\n=== " + ("Erfolgreich" if ok else "Fehlgeschlagen") + "\n")
    with open(mgr.log_path(pid), "a", encoding="utf-8") as f:
        f.write("".join(log))
    print("OK" if ok else "FEHLER\n" + err[-4000:], flush=True)
    app.exit(0 if ok else 1)


run_next()
sys.exit(app.exec())
