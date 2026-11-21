"""Lädt das Big-LaMa-Modell (TorchScript, feste Prüfsumme), prüft die Umgebung und schreibt installed.json.
Läuft mit dem Python der Plugin-Umgebung. Ausgaben: PROGRESS <0..1> / STATUS <Text>."""
import hashlib
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_URL = "https://github.com/enesmsahin/simple-lama-inpainting/releases/download/v0.1.0/big-lama.pt"
MODEL_SHA256 = "7ba7aa7ac37a4d41fdbbeba3a2af7ead18058552997e3a3cd1a3b2210c9e6b4c"
MODEL = os.path.join(HERE, "big-lama.pt")


def say(p=None, s=None):
    if p is not None:
        print(f"PROGRESS {max(0.0, min(1.0, p)):.3f}")
    if s:
        print(f"STATUS {s}")
    sys.stdout.flush()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download():
    if os.path.isfile(MODEL) and sha256(MODEL) == MODEL_SHA256:
        say(0.9, "Modell bereits vorhanden")
        return
    tmp = MODEL + ".part"
    req = urllib.request.Request(MODEL_URL, headers={"User-Agent": "Videoputzer-Plugin-Setup"})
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
                say(0.9 * done / total if total else 0.4,
                    f"Modell big-lama.pt: {done / 1e6:.0f} MB" + (f" von {total / 1e6:.0f} MB" if total else ""))
    got = sha256(tmp)
    if got != MODEL_SHA256:
        os.remove(tmp)
        raise SystemExit(f"Prüfsumme des Modells stimmt nicht (erwartet {MODEL_SHA256}, erhalten {got}).")
    os.replace(tmp, MODEL)
    say(0.9, "Modell geladen und geprüft")


def main():
    manifest = json.load(open(os.path.join(HERE, "plugin.json"), encoding="utf-8"))
    download()
    say(0.92, "Umgebung wird geprüft …")
    import numpy as np
    import torch
    import runner
    cuda = torch.cuda.is_available()
    dev = torch.device("cuda" if cuda else "cpu")
    gpu = torch.cuda.get_device_name(0) if cuda else ""
    model = runner.load_model(dev)
    img = np.random.randint(0, 255, (2, 64, 96, 3), np.uint8)
    mask = np.zeros((64, 96), bool)
    mask[20:40, 30:60] = True
    out = runner.inpaint_batch(model, list(img), mask, dev)
    assert len(out) == 2 and out[0].shape == (64, 96, 3)
    say(0.98, f"Testlauf erfolgreich auf {gpu or 'CPU'}")
    info = {
        "version": manifest["version"],
        "installed": time.strftime("%Y-%m-%d %H:%M:%S"),
        "python": sys.version.split()[0],
        "torch": torch.__version__,
        "cuda": torch.version.cuda if cuda else None,
        "gpu": gpu,
        "model": {"file": "big-lama.pt", "url": MODEL_URL, "bytes": os.path.getsize(MODEL), "sha256": MODEL_SHA256},
    }
    with open(os.path.join(HERE, "installed.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=1)
    say(1.0, "Installation abgeschlossen")


if __name__ == "__main__":
    main()
