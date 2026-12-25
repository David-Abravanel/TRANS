# Only run in the disposable Windows Server Core test container.
$ErrorActionPreference = 'Stop'
if ($env:TRANS_TEST_CONTAINER -ne '1') { throw 'Run via the isolated Windows installer workflow.' }
if (Get-Command python.exe,python3.exe,py.exe,pip.exe,pipx.exe,trans.exe -ErrorAction SilentlyContinue) {
    throw 'The clean image must not have Python, pipx or TRANS.'
}
Write-Host 'Clean Windows image: no Python, pip, pipx or TRANS on PATH.'
$app = Join-Path $env:LOCALAPPDATA 'Programs\TRANS'
$bin = Join-Path $app 'bin'
$exe = Join-Path $bin 'trans.exe'
$setup = 'C:\test\TRANS-Setup.exe'
$registry = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\David-Abravanel.TRANS_is1'
$envKey = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment')
function UserPath {
    $envKey.GetValue('Path', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
}
function Invoke-Setup([string]$File, [string]$Log) {
    $p = Start-Process -FilePath $File -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/LOG=C:\$Log.log" -PassThru -Wait
    if ($p.ExitCode -ne 0 -and $Log -ne 'missing') {
        Get-Content "C:\$Log.log" -Tail 25
        throw "$Log failed: $($p.ExitCode)"
    }
    return $p.ExitCode
}

$original = '%USERPROFILE%\Tools;C:\Other Programs\bin'
$envKey.SetValue('Path', $original, [Microsoft.Win32.RegistryValueKind]::ExpandString)
if ((Invoke-Setup $setup 'missing') -eq 0 -or (Test-Path $app) -or (Test-Path $registry) -or
    (UserPath) -cne $original -or !(Select-String -Quiet -SimpleMatch 'Google Chrome not found' C:\missing.log)) {
    throw 'Missing Chrome was not handled safely.'
}
Write-Host 'Missing Chrome rejected before installation.'

# The ephemeral runner provides its installed Chrome read-only. Do not bundle it.
$chrome = Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application'
New-Item -ItemType Directory -Path $chrome -Force | Out-Null
Copy-Item 'C:\browser\*' -Destination $chrome -Recurse
if (!(Test-Path "$chrome\chrome.exe")) { throw 'Chrome not mounted.' }
foreach ($phase in 'first','upgrade') {
    $null = Invoke-Setup $setup $phase
    if (!(Test-Path $registry) -or (UserPath) -cne "$original;$bin" -or
        !(Select-String -Quiet -SimpleMatch 'Verified: TRANS ' "C:\$phase.log")) {
        throw "$phase did not verify the CLI, register uninstall or update PATH exactly once."
    }
}
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + (UserPath)
if ((Get-Command trans.exe).Source -ne $exe) { throw 'Incorrect CLI resolution.' }
$version = trans --version
if ($LASTEXITCODE -or $version -cne 'TRANS 1.0.0-rc.1') { throw "Unexpected version: $version" }
if (!(trans --formats | Select-String 'pptx')) { throw 'Formats unavailable.' }
if (!(trans --help --help-lang he | Select-String 'Movie-TRANS-he.srt')) { throw 'Hebrew help unavailable.' }
if (Get-Command python.exe -ErrorAction SilentlyContinue) { throw 'Python leaked into PATH.' }
Write-Host "Install, reinstall, user PATH and offline checks passed: $version"

# A subsequent edit by another program must survive uninstall.
$envKey.SetValue('Path', "$(UserPath);C:\Later", [Microsoft.Win32.RegistryValueKind]::ExpandString)
$null = Invoke-Setup "$app\unins000.exe" 'uninstall'
if ((UserPath) -cne "$original;C:\Later" -or (Test-Path $app) -or (Test-Path $registry) -or
    !(Test-Path "$chrome\chrome.exe")) {
    throw 'Uninstall left registered files or changed unrelated data.'
}
Write-Host 'Clean uninstall; preserved unrelated PATH entries and Chrome.'
