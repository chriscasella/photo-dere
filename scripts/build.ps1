# Build the Windows app folder: dist\FamilyPhotoArchive\FamilyPhotoArchive.exe
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root "backend\.venv\Scripts\python.exe"

Push-Location (Join-Path $root "frontend")
npm ci --no-audit --no-fund
npm run build
Pop-Location

& $py -m PyInstaller --noconfirm --clean `
  --distpath (Join-Path $root "dist") --workpath (Join-Path $root "build") `
  (Join-Path $root "packaging\FamilyPhotoArchive.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Write-Host "Built: $(Join-Path $root 'dist\FamilyPhotoArchive\FamilyPhotoArchive.exe')"
