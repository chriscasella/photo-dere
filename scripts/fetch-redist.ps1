# Download Microsoft's offline (standalone) WebView2 Runtime installer, which the
# app's installer bundles so it works on PCs that are offline. Checks that it's
# signed by Microsoft. Not kept in git (about 280 MB).
$root = Split-Path -Parent $PSScriptRoot
$dir = Join-Path $root "packaging\redist"
New-Item -ItemType Directory -Force $dir | Out-Null
$dest = Join-Path $dir "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
$tmp = "$dest.download"
$ProgressPreference = "SilentlyContinue"
Invoke-WebRequest -Uri "https://go.microsoft.com/fwlink/?linkid=2124701" -OutFile $tmp -UseBasicParsing
$sig = Get-AuthenticodeSignature $tmp
if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch "O=Microsoft Corporation") {
  Remove-Item $tmp
  throw "The downloaded WebView2 installer isn't validly signed by Microsoft."
}
Move-Item -Force $tmp $dest
Write-Host "Saved $dest ($([math]::Round((Get-Item $dest).Length / 1MB)) MB, version $((Get-Item $dest).VersionInfo.FileVersion))"
