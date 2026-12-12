# Build the Windows app and its installer:
#   dist\FamilyPhotoArchive\FamilyPhotoArchive.exe        (the app folder)
#   dist\installer\FamilyPhotoArchive-Setup-<version>.exe (what you give people)
# Needs: backend\.venv, Node, models\*.onnx (see models\README.md),
# packaging\redist\ (scripts\fetch-redist.ps1) and Inno Setup 7 for the installer.
param([switch]$NoInstaller)

$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root "backend\.venv\Scripts\python.exe"
function Assert-Ok($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" } }

$models = @(Get-ChildItem (Join-Path $root "models") -Filter *.onnx -ErrorAction SilentlyContinue)
if ($models.Count -eq 0) { throw "No AI models in models\. See models\README.md (the app would build without AI features)." }

Push-Location (Join-Path $root "frontend")
try {
  npm ci --no-audit --no-fund; Assert-Ok "npm ci"
  npm run build; Assert-Ok "UI build"
} finally { Pop-Location }

& $py -m PyInstaller --noconfirm --clean `
  --distpath (Join-Path $root "dist") --workpath (Join-Path $root "build") `
  (Join-Path $root "packaging\FamilyPhotoArchive.spec")
Assert-Ok "PyInstaller"
Write-Host "Built app: $(Join-Path $root 'dist\FamilyPhotoArchive\FamilyPhotoArchive.exe')"
if ($NoInstaller) { return }

$webview = Join-Path $root "packaging\redist\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
if (-not (Test-Path $webview)) { throw "Missing $webview. Run scripts\fetch-redist.ps1 first." }
$iscc = @(
  (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 7\ISCC.exe"),
  (Join-Path ${env:ProgramFiles} "Inno Setup 7\ISCC.exe"),
  (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 7\ISCC.exe")
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 7 not found (https://jrsoftware.org/isdl.php)." }

$version = (& $py -c "import sys; sys.path.insert(0, r'$root\backend'); from app import __version__; print(__version__)").Trim()
& $iscc "/DAppVersion=$version" "/Q" (Join-Path $root "packaging\installer.iss")
Assert-Ok "Inno Setup"
Write-Host "Built installer: $(Join-Path $root "dist\installer\FamilyPhotoArchive-Setup-$version.exe")"
