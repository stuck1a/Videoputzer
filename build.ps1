# Baut dist\Videoputzer.exe (eine Datei, ohne Konsole). ffmpeg wird nicht eingebettet,
# sondern zur Laufzeit neben der EXE oder im PATH gesucht.
Set-Location $PSScriptRoot
if (-not (Test-Path "assets\videoputzer.ico")) { python tools\make_icon.py }
python -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name Videoputzer `
    --icon assets\videoputzer.ico `
    --add-data "assets\videoputzer.ico;assets" `
    --add-data "plugins\README.md;plugins" `
    --add-data "plugins\propainter\plugin.json;plugins\propainter" `
    --add-data "plugins\propainter\runner.py;plugins\propainter" `
    --add-data "plugins\propainter\setup_assets.py;plugins\propainter" `
    --add-data "plugins\propainter\requirements.lock;plugins\propainter" `
    --add-data "plugins\lama\plugin.json;plugins\lama" `
    --add-data "plugins\lama\runner.py;plugins\lama" `
    --add-data "plugins\lama\setup_assets.py;plugins\lama" `
    --add-data "plugins\lama\requirements.lock;plugins\lama" `
    --exclude-module tkinter --exclude-module PIL --exclude-module numpy --exclude-module cv2 `
    --distpath dist --workpath build `
    videoputzer.pyw
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Get-Item dist\Videoputzer.exe | Select-Object Name, @{n = "MB"; e = { [math]::Round($_.Length / 1MB, 1) } }
