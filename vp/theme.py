"""Farben, Stylesheet und Linien-Icons (Formen nach Lucide, ISC-Lizenz)."""
from PySide6.QtCore import Qt, QByteArray, QRectF, QSize
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap, QFont
from PySide6.QtSvg import QSvgRenderer

BG = "#121417"
PANEL = "#1a1d22"
PANEL2 = "#1d2026"
FIELD = "#22262c"
BORDER = "#2a2f37"
BORDER2 = "#343a44"
TEXT = "#e9ecef"
MUTED = "#a3acb6"
DIM = "#7d8691"
DISABLED = "#5c636e"
ACCENT = "#2f6fd6"
ACCENT_HI = "#3b7be6"
LINK = "#6aa8ff"
STAGE = "#0b0c0e"
TRACK = "#16191d"
DANGER = "#ff8a8a"

ICONS = {
    "open": '<path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5'
            'a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"/>',
    "undo": '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
    "redo": '<path d="m15 14 5-5-5-5"/><path d="M20 9H9.5a5.5 5.5 0 0 0 0 11H13"/>',
    "help": '<circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><path d="M12 17h.01"/>',
    "overlay": '<path d="m7 21-4.3-4.3c-1-1-1-2.5 0-3.4l9.6-9.6c1-1 2.5-1 3.4 0l5.6 5.6c1 1 1 2.5 0 3.4L13 21"/>'
               '<path d="M22 21H7"/><path d="m5 11 9 9"/>',
    "cut": '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4 8.12 15.88"/>'
           '<path d="M14.47 14.48 20 20"/><path d="M8.12 8.12 12 12"/>',
    "crop": '<path d="M6 2v14a2 2 0 0 0 2 2h14"/><path d="M18 22V8a2 2 0 0 0-2-2H2"/>',
    "play": '<polygon points="7 4 20 12 7 20 7 4" fill="currentColor"/>',
    "pause": '<rect x="6" y="4" width="4" height="16" fill="currentColor"/>'
             '<rect x="14" y="4" width="4" height="16" fill="currentColor"/>',
    "prev": '<polygon points="19 20 9 12 19 4 19 20"/><path d="M5 19V5"/>',
    "next": '<polygon points="5 4 15 12 5 20 5 4"/><path d="M19 5v14"/>',
    "volume": '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/>'
              '<path d="M19.07 4.93a10 10 0 0 1 0 14.14"/>',
    "mute": '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="m22 9-6 6"/><path d="m16 9 6 6"/>',
    "target": '<circle cx="12" cy="12" r="8"/><path d="M22 12h-4M6 12H2M12 6V2M12 22v-4"/>',
    "goto": '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
    "eye": '<path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>',
    "trash": '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/>'
             '<path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>',
    "export": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/><path d="M12 15V3"/>',
    "upload": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/>',
    "scan": '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/>'
            '<path d="M7 21H5a2 2 0 0 1-2-2v-2"/><rect x="7" y="7" width="10" height="10" rx="1"/>',
    "reset": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
    "edit": '<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>',
    "plus": '<path d="M5 12h14"/><path d="M12 5v14"/>',
    "minus": '<path d="M5 12h14"/>',
    "fit": '<path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M21 8V5a2 2 0 0 0-2-2h-3"/><path d="M3 16v3a2 2 0 0 0 2 2h3"/>'
           '<path d="M16 21h3a2 2 0 0 0 2-2v-3"/>',
    "plugin": '<path d="M15.39 4.39a1 1 0 0 0 1.68-.474 2.5 2.5 0 1 1 3.014 3.015 1 1 0 0 0-.474 1.68l1.683 1.682a2.414 '
              '2.414 0 0 1 0 3.414L19.61 15.39a1 1 0 0 1-1.68-.474 2.5 2.5 0 1 0-3.014 3.015 1 1 0 0 1 .474 1.68l-1.683 '
              '1.682a2.414 2.414 0 0 1-3.414 0L8.61 19.61a1 1 0 0 0-1.68.474 2.5 2.5 0 1 1-3.014-3.015 1 1 0 0 0 .474-1.68'
              'l-1.683-1.682a2.414 2.414 0 0 1 0-3.414L4.39 8.61a1 1 0 0 1 1.68.474 2.5 2.5 0 1 0 3.014-3.015 1 1 0 0 1-.474'
              '-1.68l1.683-1.682a2.414 2.414 0 0 1 3.414 0z"/>',
    "logo": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 5v14M17 5v14"/>',
    "film": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M7 3v18M17 3v18M3 7.5h4M3 12h18M3 16.5h4'
            'M17 7.5h4M17 16.5h4"/>',
}


def pixmap(name, color=TEXT, size=18, dpr=2.0):
    body = ICONS[name].replace("currentColor", color)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
           f'stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, pm.width(), pm.height()))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name, color=TEXT, size=18, on=None):
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size), QIcon.Normal, QIcon.Off)
    ic.addPixmap(pixmap(name, DISABLED, size), QIcon.Disabled, QIcon.Off)
    if on:
        ic.addPixmap(pixmap(name, on, size), QIcon.Normal, QIcon.On)
    return ic


def apply(app):
    app.setStyle("Fusion")
    f = QFont("Segoe UI")
    f.setPointSizeF(9.5)
    app.setFont(f)
    pal = QPalette()
    roles = {
        QPalette.Window: PANEL, QPalette.WindowText: TEXT, QPalette.Base: BG, QPalette.AlternateBase: PANEL2,
        QPalette.Text: TEXT, QPalette.Button: FIELD, QPalette.ButtonText: TEXT, QPalette.Highlight: ACCENT,
        QPalette.HighlightedText: "#ffffff", QPalette.ToolTipBase: FIELD, QPalette.ToolTipText: TEXT,
        QPalette.PlaceholderText: DIM, QPalette.Link: LINK, QPalette.BrightText: "#ffffff",
        QPalette.Light: BORDER2, QPalette.Midlight: BORDER2, QPalette.Mid: BORDER, QPalette.Dark: "#0e1013",
        QPalette.Shadow: "#000000",
    }
    for role, col in roles.items():
        pal.setColor(role, QColor(col))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(DISABLED))
    pal.setColor(QPalette.Disabled, QPalette.Button, QColor(PANEL2))
    app.setPalette(pal)
    app.setStyleSheet(STYLE)


STYLE = f"""
QToolTip {{ color: {TEXT}; background: {FIELD}; border: 1px solid {BORDER2}; padding: 4px 6px; }}
QPushButton {{ background: {FIELD}; color: {TEXT}; border: 1px solid {BORDER2}; border-radius: 6px;
    padding: 5px 12px; min-height: 20px; }}
QPushButton:hover {{ background: #2a2f37; border-color: #444b57; }}
QPushButton:pressed {{ background: #30363f; }}
QPushButton:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: #ffffff; }}
QPushButton:disabled {{ background: {PANEL2}; color: {DISABLED}; border-color: {BORDER}; }}
QPushButton#primary {{ background: {ACCENT}; border: 0; color: #ffffff; font-weight: 600; font-size: 10.5pt;
    min-height: 40px; border-radius: 8px; }}
QPushButton#primary:hover {{ background: {ACCENT_HI}; }}
QPushButton#primary:disabled {{ background: #26364f; color: #7f8ea3; }}
QPushButton#danger {{ color: {DANGER}; }}
QPushButton#play {{ background: {TEXT}; border: 0; border-radius: 20px; padding: 0; }}
QPushButton#play:hover {{ background: #ffffff; }}
QPushButton#play:disabled {{ background: #3a3f47; }}
QPushButton#seg {{ border: 0; border-radius: 6px; background: transparent; color: {MUTED}; padding: 4px 6px; }}
QPushButton#seg:hover {{ background: {FIELD}; color: {TEXT}; }}
QPushButton#seg:checked {{ background: {ACCENT}; color: #ffffff; }}
QWidget#cardhead {{ background: transparent; border-radius: 8px; }}
QWidget#cardhead:hover {{ background: #262a31; }}
QPushButton#recent {{ text-align: left; padding: 8px 12px; border-radius: 8px; background: {PANEL}; border-color: {BORDER}; }}
QPushButton#recent:hover {{ background: #22262c; }}
QToolButton {{ background: transparent; color: {TEXT}; border: 0; border-radius: 6px; padding: 4px; }}
QToolButton:hover {{ background: #2a2f37; }}
QToolButton:pressed {{ background: #30363f; }}
QToolButton:checked {{ background: #24344d; color: #ffffff; }}
QToolButton#rail {{ color: {MUTED}; padding: 6px 2px; border-radius: 8px; font-size: 8.5pt; }}
QToolButton#rail:checked {{ background: #24344d; color: #ffffff; border-left: 3px solid {LINK}; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#muted:disabled {{ color: {DISABLED}; }}
QLabel#title {{ font-size: 10.5pt; font-weight: 600; }}
QLabel#h1 {{ font-size: 16pt; font-weight: 600; }}
QLabel#mono {{ font-family: Consolas; }}
QLabel#kbd {{ color: {MUTED}; background: {BG}; border: 1px solid #444b57; border-radius: 4px; padding: 0 4px;
    font-family: Consolas; font-size: 8pt; }}
QLabel#kbd:disabled {{ color: {DISABLED}; border-color: {BORDER}; }}
QLabel:disabled {{ color: {DISABLED}; }}
QWidget#header, QWidget#transport {{ background: {PANEL}; }}
QWidget#header {{ border-bottom: 1px solid {BORDER}; }}
QWidget#rail {{ background: {PANEL}; border-right: 1px solid {BORDER}; }}
QWidget#side {{ background: {PANEL}; border-left: 1px solid {BORDER}; }}
QWidget#result {{ background: {PANEL2}; border-top: 1px solid {BORDER}; }}
QWidget#stage {{ background: {STAGE}; }}
QWidget#transport {{ border-top: 1px solid {BORDER}; }}
QWidget#tlbox {{ background: {TRACK}; border-top: 1px solid {BORDER}; }}
QFrame#card {{ background: transparent; border: 1px solid transparent; border-radius: 8px; }}
QFrame#card[selected="true"] {{ background: #20242a; border-color: {BORDER2}; }}
QFrame#seggroup {{ background: {BG}; border: 1px solid {BORDER2}; border-radius: 8px; }}
QFrame#drop {{ background: #171a1e; border: 2px dashed #3a414c; border-radius: 16px; }}
QScrollArea {{ background: transparent; border: 0; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QStatusBar {{ background: {PANEL}; color: {MUTED}; border-top: 1px solid {BORDER}; }}
QStatusBar QLabel {{ color: {MUTED}; padding: 0 6px; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; margin: 0; }}
QScrollBar:vertical {{ width: 10px; background: transparent; margin: 0; }}
QScrollBar::handle {{ background: #3a414c; border-radius: 4px; min-width: 24px; min-height: 24px; }}
QScrollBar::handle:hover {{ background: #4a515c; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER2}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {LINK}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {TEXT}; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }}
QSlider::handle:horizontal:disabled {{ background: {DISABLED}; }}
QLineEdit, QAbstractSpinBox, QComboBox {{ min-height: 22px; }}
QTextBrowser {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px; }}
"""


def size(n):
    return QSize(n, n)
