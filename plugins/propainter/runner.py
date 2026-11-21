"""ProPainter-Runner für den Videoputzer (Plugin-API 1).

Aufruf: python runner.py <auftrag.json>
Liest den Kontextausschnitt per ffmpeg, füllt den Maskenbereich abschnittsweise mit ProPainter auf und schreibt
den Ausgabeausschnitt verlustfrei (FFV1/MKV). Der Inferenzteil folgt inference_propainter.py des Originalprojekts
(S-Lab License 1.0), nur so umgebaut, dass die Modelle einmal geladen und lange Clips in Abschnitten verarbeitet werden.
"""
import json
import math
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "ProPainter"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import scipy.ndimage  # noqa: E402
import torch  # noqa: E402

from model.modules.flow_comp_raft import RAFT_bi  # noqa: E402
from model.recurrent_flow_completion import RecurrentFlowCompleteNet  # noqa: E402
from model.propainter import InpaintGenerator  # noqa: E402

WEIGHTS = os.path.join(HERE, "ProPainter", "weights")
NO_WIN = 0x08000000 if os.name == "nt" else 0

# Verarbeitung
MAX_AREA = 640 * 384          # größere Ausschnitte werden für die KI verkleinert (8-GB-Karten)
CHUNK, OVERLAP = 200, 16      # Bilder je Abschnitt / Überlappung als Kontext
MASK_DILATION = 4             # wie im Original-Skript
RAFT_ITER, REF_STRIDE, NEIGHBOR_LEN, SUBVIDEO_LEN = 20, 10, 10, 80

_models = None


def say(p=None, s=None):
    if p is not None:
        print(f"PROGRESS {max(0.0, min(1.0, p)):.4f}")
    if s:
        print(f"STATUS {s}")
    sys.stdout.flush()


def load_models(device):
    global _models
    if _models is None:
        raft = RAFT_bi(os.path.join(WEIGHTS, "raft-things.pth"), device)
        flow = RecurrentFlowCompleteNet(os.path.join(WEIGHTS, "recurrent_flow_completion.pth"))
        for p in flow.parameters():
            p.requires_grad = False
        flow.to(device).eval()
        model = InpaintGenerator(model_path=os.path.join(WEIGHTS, "ProPainter.pth")).to(device).eval()
        _models = (raft, flow, model)
    return _models


def get_ref_index(mid, neighbor_ids, length, ref_stride=10, ref_num=-1):
    ref_index = []
    if ref_num == -1:
        for i in range(0, length, ref_stride):
            if i not in neighbor_ids:
                ref_index.append(i)
    else:
        start_idx = max(0, mid - ref_stride * (ref_num // 2))
        end_idx = min(length, mid + ref_stride * (ref_num // 2))
        for i in range(start_idx, end_idx, ref_stride):
            if i not in neighbor_ids:
                if len(ref_index) > ref_num:
                    break
                ref_index.append(i)
    return ref_index


def inpaint(frames_np, mask_np, device, half):
    """frames_np: Liste HxWx3 uint8 (RGB, H und W durch 8 teilbar), mask_np: HxW bool. Gibt Liste HxWx3 uint8 zurück."""
    raft, flow_net, model = load_models(device)
    video_length = len(frames_np)
    h, w = mask_np.shape
    flow_mask = scipy.ndimage.binary_dilation(mask_np, iterations=MASK_DILATION).astype(np.float32)
    mask_dil = scipy.ndimage.binary_dilation(mask_np, iterations=MASK_DILATION).astype(np.float32)
    frames = torch.from_numpy(np.stack(frames_np)).permute(0, 3, 1, 2).float().div(255).unsqueeze(0) * 2 - 1
    flow_masks = torch.from_numpy(flow_mask)[None, None, None].expand(1, video_length, 1, h, w).contiguous()
    masks_dilated = torch.from_numpy(mask_dil)[None, None, None].expand(1, video_length, 1, h, w).contiguous()
    frames, flow_masks, masks_dilated = frames.to(device), flow_masks.to(device), masks_dilated.to(device)

    with torch.no_grad():
        # ---- Fluss (RAFT in fp32) ----
        short_clip_len = 12 if w <= 640 else 8 if w <= 720 else 4 if w <= 1280 else 2
        if video_length > short_clip_len:
            ff, fb = [], []
            for f in range(0, video_length, short_clip_len):
                end_f = min(video_length, f + short_clip_len)
                a, b = raft(frames[:, f:end_f] if f == 0 else frames[:, f - 1:end_f], iters=RAFT_ITER)
                ff.append(a)
                fb.append(b)
                torch.cuda.empty_cache()
            gt_flows_bi = (torch.cat(ff, dim=1), torch.cat(fb, dim=1))
        else:
            gt_flows_bi = raft(frames, iters=RAFT_ITER)
            torch.cuda.empty_cache()

        if half:
            frames, flow_masks, masks_dilated = frames.half(), flow_masks.half(), masks_dilated.half()
            gt_flows_bi = (gt_flows_bi[0].half(), gt_flows_bi[1].half())
            flow_net, model = flow_net.half(), model.half()
        else:
            flow_net, model = flow_net.float(), model.float()

        # ---- Fluss vervollständigen ----
        flow_length = gt_flows_bi[0].size(1)
        if flow_length > SUBVIDEO_LEN:
            pf, pb = [], []
            pad_len = 5
            for f in range(0, flow_length, SUBVIDEO_LEN):
                s_f = max(0, f - pad_len)
                e_f = min(flow_length, f + SUBVIDEO_LEN + pad_len)
                pad_s = max(0, f) - s_f
                pad_e = e_f - min(flow_length, f + SUBVIDEO_LEN)
                sub = (gt_flows_bi[0][:, s_f:e_f], gt_flows_bi[1][:, s_f:e_f])
                pred, _ = flow_net.forward_bidirect_flow(sub, flow_masks[:, s_f:e_f + 1])
                pred = flow_net.combine_flow(sub, pred, flow_masks[:, s_f:e_f + 1])
                pf.append(pred[0][:, pad_s:e_f - s_f - pad_e])
                pb.append(pred[1][:, pad_s:e_f - s_f - pad_e])
                torch.cuda.empty_cache()
            pred_flows_bi = (torch.cat(pf, dim=1), torch.cat(pb, dim=1))
        else:
            pred_flows_bi, _ = flow_net.forward_bidirect_flow(gt_flows_bi, flow_masks)
            pred_flows_bi = flow_net.combine_flow(gt_flows_bi, pred_flows_bi, flow_masks)
            torch.cuda.empty_cache()

        # ---- Bildausbreitung ----
        masked_frames = frames * (1 - masks_dilated)
        sub_len = min(100, SUBVIDEO_LEN)
        if video_length > sub_len:
            uf, um = [], []
            pad_len = 10
            for f in range(0, video_length, sub_len):
                s_f = max(0, f - pad_len)
                e_f = min(video_length, f + sub_len + pad_len)
                pad_s = max(0, f) - s_f
                pad_e = e_f - min(video_length, f + sub_len)
                b, t, _, _, _ = masks_dilated[:, s_f:e_f].size()
                sub = (pred_flows_bi[0][:, s_f:e_f - 1], pred_flows_bi[1][:, s_f:e_f - 1])
                prop, upd = model.img_propagation(masked_frames[:, s_f:e_f], sub, masks_dilated[:, s_f:e_f], "nearest")
                fr = frames[:, s_f:e_f] * (1 - masks_dilated[:, s_f:e_f]) + prop.view(b, t, 3, h, w) * masks_dilated[:, s_f:e_f]
                uf.append(fr[:, pad_s:e_f - s_f - pad_e])
                um.append(upd.view(b, t, 1, h, w)[:, pad_s:e_f - s_f - pad_e])
                torch.cuda.empty_cache()
            updated_frames, updated_masks = torch.cat(uf, dim=1), torch.cat(um, dim=1)
        else:
            b, t, _, _, _ = masks_dilated.size()
            prop, upd = model.img_propagation(masked_frames, pred_flows_bi, masks_dilated, "nearest")
            updated_frames = frames * (1 - masks_dilated) + prop.view(b, t, 3, h, w) * masks_dilated
            updated_masks = upd.view(b, t, 1, h, w)
            torch.cuda.empty_cache()

        # ---- Merkmalsausbreitung + Transformer ----
        comp = [None] * video_length
        neighbor_stride = NEIGHBOR_LEN // 2
        ref_num = SUBVIDEO_LEN // REF_STRIDE if video_length > SUBVIDEO_LEN else -1
        bin_mask = mask_dil.astype(np.uint8)[:, :, None]
        for f in range(0, video_length, neighbor_stride):
            nids = list(range(max(0, f - neighbor_stride), min(video_length, f + neighbor_stride + 1)))
            rids = get_ref_index(f, nids, video_length, REF_STRIDE, ref_num)
            pred = model(updated_frames[:, nids + rids], (pred_flows_bi[0][:, nids[:-1]], pred_flows_bi[1][:, nids[:-1]]),
                         masks_dilated[:, nids + rids], updated_masks[:, nids + rids], len(nids))
            pred = ((pred.view(-1, 3, h, w) + 1) / 2).float().cpu().permute(0, 2, 3, 1).numpy() * 255
            for i, idx in enumerate(nids):
                img = pred[i].astype(np.uint8) * bin_mask + frames_np[idx] * (1 - bin_mask)
                comp[idx] = img if comp[idx] is None else (
                    comp[idx].astype(np.float32) * 0.5 + img.astype(np.float32) * 0.5).astype(np.uint8)
            torch.cuda.empty_cache()
    return comp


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
    half = device.type == "cuda"
    if device.type == "cpu":
        say(s="Keine CUDA-Grafikkarte – Berechnung auf der CPU (sehr langsam)")

    # Verarbeitungsgröße (durch 8 teilbar, ggf. verkleinert)
    scale = min(1.0, math.sqrt(MAX_AREA / float(cw * ch)))
    pw, ph = max(64, int(cw * scale) // 8 * 8), max(64, int(ch * scale) // 8 * 8)
    sx, sy = pw / cw, ph / ch
    mask_full = np.zeros((ch, cw), bool)
    mask_full[my:my + mh, mx:mx + mw] = True
    mask_proc = np.zeros((ph, pw), bool)
    mask_proc[int(my * sy):int(math.ceil((my + mh) * sy)), int(mx * sx):int(math.ceil((mx + mw) * sx))] = True
    # Überblendmaske für das Einsetzen: innen 1, weicher Rand nach außen
    grow = max(3, int(math.ceil(MASK_DILATION / min(sx, sy))))
    alpha = scipy.ndimage.binary_dilation(mask_full, iterations=grow).astype(np.float32)
    alpha = cv2.GaussianBlur(alpha, (0, 0), 1.5)
    alpha[mask_full] = 1.0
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

    say(0.0, f"KI-Retusche: {n_total} Bilder, Ausschnitt {cw}×{ch}" + (f" (gerechnet {pw}×{ph})" if scale < 1 else ""))
    chunk, done, tail, eof = CHUNK, 0, [], False
    try:
        while not eof:
            new = []
            while len(new) < chunk:
                fr = read()
                if fr is None:
                    eof = True
                    break
                new.append(fr)
            if not new:
                break
            window = tail + new
            proc = [cv2.resize(f, (pw, ph), interpolation=cv2.INTER_AREA) if (pw, ph) != (cw, ch) else f
                    for f in window]
            if len(proc) == 1:  # RAFT braucht mindestens zwei Bilder
                proc = proc * 2
            while True:
                try:
                    comp = inpaint(proc, mask_proc, device, half)
                    break
                except torch.cuda.OutOfMemoryError:
                    torch.cuda.empty_cache()
                    raise SystemExit("Grafikspeicher reicht nicht – Rechteck kleiner ziehen oder andere Programme schließen.")
            comp = comp[len(tail):len(tail) + len(new)]
            for orig, c in zip(new, comp):
                if (pw, ph) != (cw, ch):
                    c = cv2.resize(c, (cw, ch), interpolation=cv2.INTER_CUBIC)
                o = orig[oy:oy + oh, ox:ox + ow].astype(np.float32)
                c = c[oy:oy + oh, ox:ox + ow].astype(np.float32)
                res = np.clip(o * (1 - alpha) + c * alpha + 0.5, 0, 255).astype(np.uint8)
                writer.stdin.write(res.tobytes())
            done += len(new)
            tail = window[-OVERLAP:]
            say(done / max(1, n_total), f"KI-Retusche: {done} von {n_total} Bildern")
    finally:
        reader.kill()
        writer.stdin.close()
        writer.wait()
    if done == 0 or writer.returncode != 0:
        raise SystemExit("Keine Bilder verarbeitet.")
    os.replace(part, out_path)
    say(1.0, "Fertig")


if __name__ == "__main__":
    main(sys.argv[1])
