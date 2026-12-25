$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'TRANS requires Windows and Google Chrome.' }
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
        throw 'Install Python 3.12 with the Windows py launcher.'
    }
    py -3.12 -m venv (Join-Path $PSScriptRoot '.venv')
    if ($LASTEXITCODE) { throw 'Install Python 3.12 with the Windows py launcher.' }
}
& $python -m pip install $PSScriptRoot
if ($LASTEXITCODE) { throw 'TRANS installation failed.' }
$trans = Join-Path $PSScriptRoot '.venv\Scripts\trans.exe'
& $trans --version
if ($LASTEXITCODE) { throw 'TRANS startup check failed.' }
Write-Host "Installed. To run from PowerShell: & `"$trans`" --help"
