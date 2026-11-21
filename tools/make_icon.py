"""Erzeugt assets/videoputzer.ico und .png (Filmbild mit Wischer und Funkeln)."""
import io
import os
import sys

from PIL import Image
from PySide6.QtCore import Qt, QRectF, QPointF, QBuffer, QIODevice
from PySide6.QtGui import QImage, QPainter, QColor, QLinearGradient, QPainterPath, QPen
from PySide6.QtWidgets import QApplication

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def star(cx, cy, r):
    p = QPainterPath()
    k = r * 0.22
    p.moveTo(cx, cy - r)
    p.quadTo(cx + k, cy - k, cx + r, cy)
    p.quadTo(cx + k, cy + k, cx, cy + r)
    p.quadTo(cx - k, cy + k, cx - r, cy)
    p.quadTo(cx - k, cy - k, cx, cy - r)
    return p


def draw(size=256):
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 256
    # Hintergrund
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0, QColor(33, 150, 243))
    g.setColorAt(1, QColor(13, 71, 161))
    p.setBrush(g)
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(8 * s, 8 * s, 240 * s, 240 * s), 52 * s, 52 * s)
    # Filmbild
    frame = QRectF(40 * s, 64 * s, 176 * s, 128 * s)
    p.setBrush(QColor(255, 255, 255))
    p.drawRoundedRect(frame, 14 * s, 14 * s)
    p.setBrush(QColor(13, 71, 161))
    for i in range(6):
        x = 52 * s + i * 28 * s
        p.drawRoundedRect(QRectF(x, 72 * s, 14 * s, 10 * s), 3 * s, 3 * s)
        p.drawRoundedRect(QRectF(x, 174 * s, 14 * s, 10 * s), 3 * s, 3 * s)
    inner = QRectF(52 * s, 90 * s, 152 * s, 76 * s)
    g2 = QLinearGradient(inner.topLeft(), inner.bottomRight())
    g2.setColorAt(0, QColor(129, 212, 250))
    g2.setColorAt(1, QColor(77, 182, 172))
    p.setBrush(g2)
    p.drawRoundedRect(inner, 6 * s, 6 * s)
    # "Einblendung" oben rechts, halb weggewischt
    p.setBrush(QColor(255, 152, 0))
    p.drawRoundedRect(QRectF(150 * s, 98 * s, 46 * s, 20 * s), 4 * s, 4 * s)
    p.setPen(QPen(QColor(255, 255, 255, 230), 10 * s, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(140 * s, 132 * s), QPointF(206 * s, 96 * s))
    # Funkeln
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 235, 59))
    p.drawPath(star(196 * s, 60 * s, 30 * s))
    p.drawPath(star(222 * s, 98 * s, 13 * s))
    p.end()
    return img


def to_pil(qimg):
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    qimg.save(buf, "PNG")
    return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA")


def main():
    QApplication.instance() or QApplication(sys.argv)
    os.makedirs(os.path.join(ROOT, "assets"), exist_ok=True)
    big = draw(256)
    big.save(os.path.join(ROOT, "assets", "videoputzer.png"))
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    imgs = [to_pil(draw(n)) for n in sizes]
    imgs[-1].save(os.path.join(ROOT, "assets", "videoputzer.ico"), sizes=[(n, n) for n in sizes],
                  append_images=imgs[:-1])
    print("ok")


if __name__ == "__main__":
    main()
