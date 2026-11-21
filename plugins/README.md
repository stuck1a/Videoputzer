# Videoputzer-Plugins

Plugins erweitern den Videoputzer um zusätzliche Entfernungsarten für Einblendungen (z. B. KI-Retusche).
Sie laufen in einer **eigenen Python-Umgebung** außerhalb der EXE, damit große Abhängigkeiten wie PyTorch
die App nicht aufblähen und jedes Plugin unabhängig installiert, aktualisiert und entfernt werden kann.

## Vorhandene Plugins

| ID | Art | Modell / Lizenz | Eigenschaften |
|---|---|---|---|
| `propainter` | KI | ProPainter, S-Lab License 1.0 (nicht-kommerziell) | Video-Inpainting mit Nachbarbildern; beste Qualität bei bewegtem Hintergrund, langsamer |
| `lama` | KI schnell | Big-LaMa (TorchScript), Apache 2.0 | Bild für Bild, ca. 5× schneller; übernimmt bei ruhiger Umgebung die letzte Füllung gegen Flimmern |

## Ablage

| Was | Wo |
|---|---|
| Quellen (werden mit der EXE ausgeliefert) | `plugins/<id>/` in diesem Projekt |
| Installation | `<Plugin-Ordner>/<id>/` – Standard `E:\AImodels\Videoputzer-Plugins`, sonst `%LOCALAPPDATA%\Videoputzer\Plugins`; in der App unter *Plugins* änderbar |
| Python-Umgebung des Plugins | `<Plugin-Ordner>/<id>/env/` |
| Installationsprotokoll | `<Plugin-Ordner>/<id>/install.log` |
| Installationsnachweis | `<Plugin-Ordner>/<id>/installed.json` (Version, Paketstände, Prüfsummen der Modelle) |
| Zwischenspeicher berechneter Ausschnitte | `<Plugin-Ordner>/_cache/` (wird nach 30 Tagen ohne Nutzung gelöscht) |

Aktiviert/deaktiviert wird in der App; der Zustand liegt in den App-Einstellungen, nicht im Plugin-Ordner.

## Manifest `plugin.json` (API 1)

```json
{
  "api": 1,
  "id": "propainter",
  "name": "KI-Retusche (ProPainter)",
  "version": "1.0.0",
  "description": "…",
  "license": "…",
  "homepage": "https://…",
  "download_size": "ca. 3,5 GB",
  "requires": "…",
  "method": {"key": "propainter", "label": "KI", "tip": "…"},
  "install": [
    {"label": "…", "run": ["{uv}", "venv", "--python", "3.11", "{env}"]},
    {"label": "…", "run": ["{python}", "{plugin}/setup_assets.py"]}
  ],
  "runner": ["{python}", "{plugin}/runner.py"]
}
```

Platzhalter: `{uv}` (uv aus dem PATH), `{env}` (Umgebungsordner), `{python}` (Python der Umgebung),
`{plugin}` (Installationsordner des Plugins). `method.key` darf keiner der eingebauten Arten
(`delogo`, `blur`, `box`) entsprechen.

Installation: Die App kopiert die Quellen nach `<Plugin-Ordner>/<id>/` und führt die `install`-Schritte
nacheinander aus. Der letzte Schritt muss `installed.json` mit mindestens `{"version": "<Manifest-Version>"}`
schreiben; erst dann gilt das Plugin als installiert.

## Runner-Aufruf

`runner … <auftrag.json>` – Auftrag:

```json
{
  "api": 1,
  "ffmpeg": "D:/Programme/FFMPEG/bin/ffmpeg.exe",
  "input": "D:/Videos/film.mp4",
  "fps": 25.0,
  "t0": 12.48,
  "frames": 310,
  "crop": [x, y, w, h],
  "mask": [x, y, w, h],
  "out":  [x, y, w, h],
  "output": "…/_cache/<schlüssel>.mkv"
}
```

- `crop`: Bildausschnitt in Videopixeln, den das Plugin als Kontext lesen darf.
- `mask`: zu entfernender Bereich, relativ zu `crop`.
- `out`: Ausschnitt, der geschrieben werden muss, relativ zu `crop` (umschließt `mask`).
- Ab `t0` (bildgenau) genau `frames` Bilder verarbeiten.
- Ergebnis: verlustfreies Video (z. B. FFV1/MKV) der Größe `out`, ein Bild pro Eingangsbild, nach `output`.
  Zuerst unter `output + ".part"` schreiben und erst am Ende umbenennen.

Ausgaben auf stdout (je Zeile): `PROGRESS 0.42` (Anteil 0–1) und `STATUS <Text>`. Exitcode 0 = Erfolg.

Die App setzt das Ergebnis per ffmpeg-`overlay` an Position `crop + out` und mit Startzeit `t0` ins Video ein
und kodiert danach wie gewohnt mit dem Codec und der Bitrate des Originals.
