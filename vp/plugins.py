"""Plugin-Verwaltung (API 1): Katalog, Installation, Aktivierung, Aufträge und Zwischenspeicher.
Spezifikation: plugins/README.md"""
import glob
import hashlib
import json
import math
import os
import shutil
import sys
import time
from dataclasses import dataclass

from . import media

API = 1
CACHE_DAYS = 30


def bundled_dir():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "plugins")


def default_root():
    if os.path.isdir("E:\\"):
        return r"E:\AImodels\Videoputzer-Plugins"
    return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Videoputzer", "Plugins")


def find_uv():
    return shutil.which("uv")


@dataclass
class AiClip:
    mark_id: int
    path: str          # Ergebnisdatei (Zwischenspeicher)
    t0: float
    x: int             # Einsetzposition im Video
    y: int
    frames: int
    job: dict          # Auftrag für den Runner
    plugin: dict       # Manifest

    @property
    def ready(self):
        return os.path.isfile(self.path)


class Manager:
    def __init__(self, settings):
        self.settings = settings
        self.catalog = {}
        for f in sorted(glob.glob(os.path.join(bundled_dir(), "*", "plugin.json"))):
            try:
                with open(f, encoding="utf-8") as fh:
                    m = json.load(fh)
            except (OSError, ValueError):
                continue
            if m.get("api") == API and m.get("id"):
                m["_src"] = os.path.dirname(f)
                self.catalog[m["id"]] = m
        self.catalog = dict(sorted(self.catalog.items(), key=lambda kv: kv[1]["name"]))

    # ----- Orte
    def root(self):
        return self.settings.value("plugin_dir", default_root())

    def set_root(self, path):
        self.settings.setValue("plugin_dir", path)

    def dir(self, pid):
        return os.path.join(self.root(), pid)

    def env(self, pid):
        return os.path.join(self.dir(pid), "env")

    def python(self, pid):
        return os.path.join(self.env(pid), "Scripts" if os.name == "nt" else "bin",
                            "python.exe" if os.name == "nt" else "python")

    def cache_dir(self):
        return os.path.join(self.root(), "_cache")

    # ----- Zustand
    def installed_info(self, pid):
        try:
            with open(os.path.join(self.dir(pid), "installed.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def is_installed(self, pid):
        info = self.installed_info(pid)
        return bool(info) and os.path.isfile(self.python(pid))

    def needs_update(self, pid):
        info = self.installed_info(pid)
        return bool(info) and info.get("version") != self.catalog[pid]["version"]

    def is_enabled(self, pid):
        return self.settings.value(f"plugins/{pid}/enabled", True, type=bool)

    def set_enabled(self, pid, on):
        self.settings.setValue(f"plugins/{pid}/enabled", bool(on))

    def active(self):
        return [m for pid, m in self.catalog.items() if self.is_installed(pid) and self.is_enabled(pid)]

    def methods(self):
        return [(m["method"]["key"], m["method"]["label"], m["method"]["tip"]) for m in self.active()]

    def by_method(self, key):
        return next((m for m in self.active() if m["method"]["key"] == key), None)

    def known_method(self, key):
        return next((m for m in self.catalog.values() if m["method"]["key"] == key), None)

    # ----- Installation
    def expand(self, args, pid):
        rep = {"{uv}": find_uv() or "uv", "{env}": self.env(pid), "{python}": self.python(pid), "{plugin}": self.dir(pid)}
        out = []
        for a in args:
            for k, v in rep.items():
                a = a.replace(k, v)
            out.append(a)
        return out

    def prepare_install(self, pid):
        """Kopiert die Quellen in den Installationsordner und liefert die Schritte (label, args)."""
        m = self.catalog[pid]
        d = self.dir(pid)
        os.makedirs(d, exist_ok=True)
        try:
            os.remove(os.path.join(d, "installed.json"))
        except OSError:
            pass
        for f in os.listdir(m["_src"]):
            src = os.path.join(m["_src"], f)
            if os.path.isfile(src) and not f.startswith("__"):
                shutil.copy2(src, os.path.join(d, f))
        return [(s["label"], self.expand(s["run"], pid)) for s in m["install"]]

    def uninstall(self, pid):
        shutil.rmtree(self.dir(pid), ignore_errors=False)

    def log_path(self, pid):
        return os.path.join(self.dir(pid), "install.log")

    # ----- Zwischenspeicher
    def cache_size(self):
        total = 0
        for f in glob.glob(os.path.join(self.cache_dir(), "*")):
            try:
                total += os.path.getsize(f)
            except OSError:
                pass
        return total

    def clear_cache(self):
        shutil.rmtree(self.cache_dir(), ignore_errors=True)

    def prune_cache(self, days=CACHE_DAYS):
        limit = time.time() - days * 86400
        for f in glob.glob(os.path.join(self.cache_dir(), "*")):
            try:
                if os.path.getmtime(f) < limit or f.endswith(".part"):
                    os.remove(f)
            except OSError:
                pass

    # ----- Aufträge
    def clip(self, plugin, path, info, mark, scale, window=None):
        """Plant den KI-Ausschnitt einer Einblendung. window=(a, b) begrenzt die Zeit (Vorschau)."""
        W, H, fps, dur = info["w"], info["h"], info["fps"], info["dur"]
        x, y, w, h = media.to_pixels(mark.rect, info, scale)
        # Kontext rund um die Markierung
        m = int(min(256, max(48, max(w, h) * 0.5)))
        cx, cy = max(0, x - m) & ~1, max(0, y - m) & ~1
        cw, ch = (min(W, x + w + m) - cx) & ~1, (min(H, y + h + m) - cy) & ~1
        g = 8  # Rand für die weiche Überblendung
        ox, oy = max(0, x - g - cx) & ~1, max(0, y - g - cy) & ~1
        ow, oh = (min(cw, x + w + g - cx) - ox) & ~1, (min(ch, y + h + g - cy) - oy) & ~1
        s = max(0.0, mark.start - media.PAD)
        e = min(dur, (mark.end if mark.end is not None else dur) + media.PAD)
        if window:
            s, e = max(s, window[0]), min(e, window[1])
        last = max(0, int(math.floor(dur * fps + 1e-6)) - 1)
        k0 = min(last, int(math.ceil(s * fps - 1e-6)))
        k1 = min(last, int(math.floor(e * fps + 1e-6)))
        frames = max(1, k1 - k0 + 1)
        t0 = k0 / fps
        try:
            st = os.stat(path)
            ident = [os.path.abspath(path).lower(), st.st_size, int(st.st_mtime)]
        except OSError:
            ident = [os.path.abspath(path).lower()]
        key = hashlib.sha1(json.dumps([plugin["id"], plugin["version"], ident, round(fps, 6), k0, frames,
                                       [cx, cy, cw, ch], [x - cx, y - cy, w, h], [ox, oy, ow, oh]]).encode()).hexdigest()[:24]
        out = os.path.join(self.cache_dir(), f"{plugin['id']}_{key}.mkv")
        job = {"api": API, "ffmpeg": media.FFMPEG, "input": os.path.abspath(path), "fps": fps, "t0": t0,
               "frames": frames, "crop": [cx, cy, cw, ch], "mask": [x - cx, y - cy, w, h],
               "out": [ox, oy, ow, oh], "output": out}
        return AiClip(mark.id, out, t0, cx + ox, cy + oy, frames, job, plugin)

    def clips(self, path, info, marks, scale, default_method, window=None):
        out = []
        for m in marks:
            if m.kind != "region" or not m.rect:
                continue
            key = m.method or default_method
            if key in media.BUILTIN:
                continue
            plugin = self.by_method(key)
            if not plugin:
                continue  # media.video_filters meldet die fehlende Art
            if window:
                s, e = max(0.0, m.start - media.PAD), (m.end if m.end is not None else info["dur"]) + media.PAD
                if e < window[0] or s > window[1]:
                    continue
            out.append(self.clip(plugin, path, info, m, scale, window))
        return out

    def runner_step(self, clip, tmpdir, label):
        os.makedirs(self.cache_dir(), exist_ok=True)
        jp = os.path.join(tmpdir, f"auftrag_{clip.mark_id}_{os.path.basename(clip.path)}.json")
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(clip.job, f, indent=1)
        args = self.expand(clip.plugin["runner"], clip.plugin["id"]) + [jp]
        return (label, args, clip.frames / max(1.0, clip.job["fps"]))
