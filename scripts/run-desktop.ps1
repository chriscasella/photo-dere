# Build the UI and open the app in its desktop window, as end users will see it.
# Uses a separate dev data folder so it never touches a real installed copy's settings.
$root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $root "frontend"); npm run build; Pop-Location
$env:PHOTO_ARCHIVE_DATA_DIR = Join-Path $root ".devdata"
& (Join-Path $root "backend\.venv\Scripts\python.exe") (Join-Path $root "backend\desktop.py") @args
