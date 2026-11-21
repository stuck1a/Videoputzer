"""Lädt den ProPainter-Code (fester Commit) und die Modellgewichte, prüft die Umgebung und schreibt installed.json.
Läuft mit dem Python der Plugin-Umgebung. Ausgaben: PROGRESS <0..1> / STATUS <Text>."""
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
COMMIT = "326782529a63d997cab80ab21439b92ed422b3d3"
CODE_URL = f"https://github.com/sczhou/ProPainter/archive/{COMMIT}.zip"
WEIGHTS_URL = "https://github.com/sczhou/ProPainter/releases/download/v0.1.0/"
WEIGHTS = ["raft-things.pth", "recurrent_flow_completion.pth", "ProPainter.pth"]
CODE_DIR = os.path.join(HERE, "ProPainter")
KEEP = ("model", "RAFT", "LICENSE", "README.md")


def say(p=None, s=None):
    if p is not None:
        print(f"PROGRESS {max(0.0, min(1.0, p)):.3f}")
    if s:
        print(f"STATUS {s}")
    sys.stdout.flush()


def download(url, dest, p0, p1, label):
    if os.path.isfile(dest) and os.path.getsize(dest) > 0:
        say(p1, f"{label}: bereits vorhanden")
        return
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "Videoputzer-Plugin-Setup"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, 0.0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if time.time() - last > 0.5:
                last = time.time()
                frac = done / total if total else 0.5
                say(p0 + (p1 - p0) * frac, f"{label}: {done / 1e6:.0f} MB" + (f" von {total / 1e6:.0f} MB" if total else ""))
    os.replace(tmp, dest)
    say(p1, f"{label}: fertig")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    manifest = json.load(open(os.path.join(HERE, "plugin.json"), encoding="utf-8"))
    # Code
    if not os.path.isdir(os.path.join(CODE_DIR, "model")):
        zpath = os.path.join(HERE, "propainter-code.zip")
        download(CODE_URL, zpath, 0.0, 0.05, "ProPainter-Code")
        tmp = os.path.join(HERE, "_extract")
        shutil.rmtree(tmp, ignore_errors=True)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(tmp)
        top = os.path.join(tmp, os.listdir(tmp)[0])
        os.makedirs(CODE_DIR, exist_ok=True)
        for name in KEEP:
            src = os.path.join(top, name)
            if os.path.isdir(src):
                shutil.copytree(src, os.path.join(CODE_DIR, name), dirs_exist_ok=True)
            elif os.path.isfile(src):
                shutil.copy2(src, CODE_DIR)
        shutil.rmtree(tmp, ignore_errors=True)
        os.remove(zpath)
    # Modelle
    wdir = os.path.join(CODE_DIR, "weights")
    os.makedirs(wdir, exist_ok=True)
    spans = [(0.05, 0.25), (0.25, 0.35), (0.35, 0.9)]
    for name, (a, b) in zip(WEIGHTS, spans):
        download(WEIGHTS_URL + name, os.path.join(wdir, name), a, b, f"Modell {name}")
    # Prüfen
    say(0.92, "Umgebung wird geprüft …")
    import torch
    sys.path.insert(0, CODE_DIR)
    import runner  # noqa: F401  (prüft Importe des Modellcodes)
    cuda = torch.cuda.is_available()
    gpu = torch.cuda.get_device_name(0) if cuda else ""
    if cuda:
        runner.load_models(torch.device("cuda"))
        say(0.98, f"Modelle geladen auf {gpu}")
    else:
        say(0.98, "Keine CUDA-Grafikkarte gefunden – das Plugin läuft dann sehr langsam auf der CPU.")
    info = {
        "version": manifest["version"],
        "installed": time.strftime("%Y-%m-%d %H:%M:%S"),
        "propainter_commit": COMMIT,
        "python": sys.version.split()[0],
        "torch": torch.__version__,
        "cuda": torch.version.cuda if cuda else None,
        "gpu": gpu,
        "weights": {n: {"bytes": os.path.getsize(os.path.join(wdir, n)), "sha256": sha256(os.path.join(wdir, n))}
                    for n in WEIGHTS},
    }
    with open(os.path.join(HERE, "installed.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=1)
    say(1.0, "Installation abgeschlossen")


if __name__ == "__main__":
    main()
