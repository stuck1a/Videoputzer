"""LaMa-Runner für den Videoputzer (Plugin-API 1).

Aufruf: python runner.py <auftrag.json>
Füllt den Maskenbereich jedes Bildes einzeln mit Big-LaMa (TorchScript) auf. Gegen Flimmern bei ruhigem Hintergrund:
Ändert sich die Umgebung der Maske gegenüber dem zuletzt berechneten Bild kaum, wird dessen Füllung wiederverwendet.
"""
import json
import math
import os
import subprocess
import sys
import warnings

import cv2
import numpy as np
import torch

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(HERE, "big-lama.pt")
NO_WIN = 0x08000000 if os.name == "nt" else 0

MAX_AREA = 1024 * 768   # größere Ausschnitte werden für das Modell verkleinert
BATCH = 8
MASK_DILATION = 4
STATIC_DIFF = 1.5       # mittlere Abweichung (0–255) der Umgebung, unter der die letzte Füllung bleibt


def say(p=None, s=None):
    if p is not None:
        print(f"PROGRESS {max(0.0, min(1.0, p)):.4f}")
    if s:
        print(f"STATUS {s}")
    sys.stdout.flush()


def load_model(device):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FutureWarning)  # TorchScript gilt als veraltet, funktioniert aber
        model = torch.jit.load(MODEL, map_location=device)
    model.eval()
    return model.to(device)


def _pad8(x):
    h, w = x.shape[-2:]
    ph, pw = (8 - h % 8) % 8, (8 - w % 8) % 8
    if ph or pw:
        x = torch.nn.functional.pad(x, (0, pw, 0, ph), mode="reflect" if min(h, w) > max(ph, pw) else "replicate")
    return x


def inpaint_batch(model, frames, mask, device):
    """frames: Liste HxWx3 uint8 (RGB), mask: HxW bool. Gibt Liste HxWx3 uint8 zurück."""
    h, w = mask.shape
    img = torch.from_numpy(np.stack(frames)).permute(0, 3, 1, 2).float().div(255).to(device)
    m = torch.from_numpy(mask.astype(np.float32))[None, None].expand(len(frames), 1, h, w).to(device)
    with torch.inference_mode():
        try:
            out = model(_pad8(img), (_pad8(m) > 0).float())
        except RuntimeError:
            if len(frames) == 1:
                raise
            return [r for f in frames for r in inpaint_batch(model, [f], mask, device)]
    out = out[:, :, :h, :w].clamp(0, 1).mul(255).round().byte().permute(0, 2, 3, 1).cpu().numpy()
    return list(out)


def main(job_path):
    job = json.load(open(job_path, encoding="utf-8"))
    if job.get("api") != 1:
        raise SystemExit("Nicht unterstützte Auftragsversion")
    ff, fps, t0, n_total = job["ffmpeg"], float(job["fps"]), float(job["t0"]), int(job["frames"])
    cx, cy, cw, ch = job["crop"]
    mx, my, mw, mh = job["mask"]
    ox, oy, ow, oh = job["out"]
    out_path = job["output"]

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device.type == "cpu":
        say(s="Keine CUDA-Grafikkarte – Berechnung auf der CPU (langsam)")
    model = load_model(device)

    scale = min(1.0, math.sqrt(MAX_AREA / float(cw * ch)))
    pw, ph = max(32, int(round(cw * scale))), max(32, int(round(ch * scale)))
    sx, sy = pw / cw, ph / ch
    k = np.ones((3, 3), np.uint8)
    mask_full = np.zeros((ch, cw), np.uint8)
    mask_full[my:my + mh, mx:mx + mw] = 1
    mask_proc = np.zeros((ph, pw), np.uint8)
    mask_proc[int(my * sy):int(math.ceil((my + mh) * sy)), int(mx * sx):int(math.ceil((mx + mw) * sx))] = 1
    mask_proc = cv2.dilate(mask_proc, k, iterations=MASK_DILATION).astype(bool)
    # Umgebung für den Ruhe-Vergleich: Ring um die Maske
    ring = cv2.dilate(mask_proc.astype(np.uint8), k, iterations=16).astype(bool) & ~mask_proc
    # Überblendmaske: innen 1, weicher Rand
    grow = max(3, int(math.ceil(MASK_DILATION / min(sx, sy))))
    alpha = cv2.dilate(mask_full, k, iterations=grow).astype(np.float32)
    alpha = cv2.GaussianBlur(alpha, (0, 0), 1.5)
    alpha[mask_full.astype(bool)] = 1.0
    alpha = alpha[oy:oy + oh, ox:ox + ow, None]

    reader = subprocess.Popen(
        [ff, "-v", "error", "-nostdin", "-ss", f"{max(0.0, t0 - 0.5 / fps):.6f}", "-i", job["input"],
         "-frames:v", str(n_total), "-an", "-sn", "-vf", f"crop={cw}:{ch}:{cx}:{cy}",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        stdout=subprocess.PIPE, creationflags=NO_WIN)
    part = out_path + ".part"
    writer = subprocess.Popen(
        [ff, "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{ow}x{oh}",
         "-r", f"{fps:.6f}", "-i", "-", "-c:v", "ffv1", "-level", "3", "-f", "matroska", part],
        stdin=subprocess.PIPE, creationflags=NO_WIN)
    fsize = cw * ch * 3

    def read():
        buf = reader.stdout.read(fsize)
        if len(buf) < fsize:
            return None
        return np.frombuffer(buf, np.uint8).reshape(ch, cw, 3)

    say(0.0, f"KI-Retusche schnell: {n_total} Bilder, Ausschnitt {cw}×{ch}" +
        (f" (gerechnet {pw}×{ph})" if scale < 1 else ""))
    done, reused, eof = 0, 0, False
    last_ctx, last_fill = None, None
    try:
        while not eof:
            batch = []
            while len(batch) < BATCH:
                fr = read()
                if fr is None:
                    eof = True
                    break
                batch.append(fr)
            if not batch:
                break
            procs = [cv2.resize(f, (pw, ph), interpolation=cv2.INTER_AREA) if (pw, ph) != (cw, ch) else f
                     for f in batch]
            # Bilder mit unveränderter Umgebung übernehmen die letzte Füllung, der Rest wird gerechnet
            todo, fills = [], [None] * len(batch)
            for i, p in enumerate(procs):
                ctx = p[ring].astype(np.float32)
                if last_ctx is not None and np.abs(ctx - last_ctx).mean() < STATIC_DIFF:
                    fills[i] = "last"
                else:
                    todo.append(i)
                    last_ctx = ctx
            results = inpaint_batch(model, [procs[i] for i in todo], mask_proc, device) if todo else []
            res_by = dict(zip(todo, results))
            for i, orig in enumerate(batch):
                if i in res_by:
                    c = res_by[i]
                    if (pw, ph) != (cw, ch):
                        c = cv2.resize(c, (cw, ch), interpolation=cv2.INTER_CUBIC)
                    last_fill = c[oy:oy + oh, ox:ox + ow].astype(np.float32)
                else:
                    reused += 1
                o = orig[oy:oy + oh, ox:ox + ow].astype(np.float32)
                res = np.clip(o * (1 - alpha) + last_fill * alpha + 0.5, 0, 255).astype(np.uint8)
                writer.stdin.write(res.tobytes())
            done += len(batch)
            say(done / max(1, n_total), f"KI-Retusche schnell: {done} von {n_total} Bildern")
    finally:
        reader.kill()
        writer.stdin.close()
        writer.wait()
    if done == 0 or writer.returncode != 0:
        raise SystemExit("Keine Bilder verarbeitet.")
    os.replace(part, out_path)
    say(1.0, f"Fertig ({reused} Bilder mit ruhiger Umgebung übernommen)")


if __name__ == "__main__":
    main(sys.argv[1])
