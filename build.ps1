param([switch]$SkipTests)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $pythonExe)) { throw 'Create .venv and install requirements-dev.txt first. See README.md.' }
if (!$SkipTests) {
    & $pythonExe -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
}
& $pythonExe tools/prepare_assets.py
if ($LASTEXITCODE -ne 0) { throw 'Asset preparation failed' }
$iconFile = Join-Path $PSScriptRoot 'assets\app.ico'
$noticesDir = Join-Path $PSScriptRoot 'third_party'
$extraResources = @()
# Some managed Python runtimes require this extra SSL policy resource.
# Preserve that policy when freezing; never disable TLS certificate validation.
$sslPolicyFile = & $pythonExe -c "import ssl;from pathlib import Path;print(Path(ssl.__file__).with_name('codex-rejected-cas.pem'))"
if (Test-Path -LiteralPath $sslPolicyFile) {
    $extraResources += @('--add-data', ($sslPolicyFile + ';.'))
}
& $pythonExe -m PyInstaller --noconfirm --clean --onefile --windowed --name JinFrame --icon $iconFile --add-data ($iconFile + ';assets') --add-data ($noticesDir + ';third_party') @extraResources --distpath dist --workpath work/build --specpath work app.py
if ($LASTEXITCODE -ne 0) { throw 'EXE build failed' }
Write-Host 'EXE ready: dist\JinFrame.exe'
