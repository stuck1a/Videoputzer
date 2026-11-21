"""Externe Prozesse (ffmpeg, Plugin-Installation, Plugin-Runner) mit Fortschrittsmeldung."""
import re

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal


class Job(QObject):
    """Versteht ffmpeg-Fortschritt (-progress pipe:1, out_time_us=…) und Plugin-Zeilen (PROGRESS x / STATUS text)."""
    progress = Signal(float)
    status = Signal(str)
    done = Signal(bool, str, bool)  # ok, Protokoll, abgebrochen

    def __init__(self, args, total, parent, env=None, keep_stdout=False):
        super().__init__(parent)
        self.total, self.log, self.buf, self.canceled, self.finished_ = max(0.1, total or 0.1), "", "", False, False
        self.keep_stdout = keep_stdout
        self.proc = QProcess(self)
        self.proc.setProgram(args[0])
        self.proc.setArguments([str(a) for a in args[1:]])
        e = QProcessEnvironment.systemEnvironment()
        e.insert("PYTHONUNBUFFERED", "1")
        e.insert("PYTHONIOENCODING", "utf-8")
        for k, v in (env or {}).items():
            e.insert(k, v)
        self.proc.setProcessEnvironment(e)
        self.proc.readyReadStandardOutput.connect(self._out)
        self.proc.readyReadStandardError.connect(self._err)
        self.proc.finished.connect(self._fin)
        self.proc.errorOccurred.connect(self._error)

    def start(self):
        self.proc.start()

    def cancel(self):
        self.canceled = True
        self.proc.kill()

    def _out(self):
        text = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        self.buf += text
        vals = [int(x) for x in re.findall(r"out_time_us=(\d+)", self.buf)]
        if vals:
            self.progress.emit(min(1.0, vals[-1] / 1e6 / self.total))
        lines = self.buf.split("\n")
        self.buf = lines[-1][-300:]
        for line in lines[:-1]:
            line = line.strip()
            if line.startswith("PROGRESS "):
                try:
                    self.progress.emit(min(1.0, float(line[9:])))
                except ValueError:
                    pass
            elif line.startswith("STATUS "):
                self.status.emit(line[7:])
                self.log += line[7:] + "\n"
            elif self.keep_stdout and line and not line.startswith(("out_time", "progress=", "frame=")):
                self.log += line + "\n"
        self.log = self.log[-400000:]

    def _err(self):
        self.log = (self.log + bytes(self.proc.readAllStandardError()).decode("utf-8", "replace"))[-400000:]

    def _fin(self, code, status):
        if not self.finished_:
            self.finished_ = True
            self.done.emit(code == 0 and status == QProcess.NormalExit and not self.canceled, self.log, self.canceled)

    def _error(self, err):
        if err == QProcess.FailedToStart and not self.finished_:
            self.finished_ = True
            self.done.emit(False, f"{self.proc.program()} konnte nicht gestartet werden.", False)
