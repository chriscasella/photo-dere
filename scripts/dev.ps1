# Development: backend with auto-reload on :8765 + Vite dev server on :5173.
# Open http://localhost:5173 in a browser (folder pickers fall back to typed paths).
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root "backend\.venv\Scripts\python.exe"
$env:PHOTO_ARCHIVE_DATA_DIR = Join-Path $root ".devdata"
Start-Process -NoNewWindow -FilePath $py -WorkingDirectory (Join-Path $root "backend") `
  -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8765", "--reload"
Set-Location (Join-Path $root "frontend")
npm run dev
