# Test of `.\setup.ps1 -Update` while Studio runs, with the real uv and npm (Windows PowerShell 5.1, CI only).
#
# Windows does not replace a program that runs, so the update only prepares everything and the next start finishes it.
# Three throwaway releases are made from this checkout: v9.0.0 is installed and started, v9.0.1 comes while it runs, and
# v9.0.2 cannot be installed at all, so the start has to go back by itself. Models are never downloaded.
#
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\ci\setup_update_windows.ps1 -Work <new folder>
param([Parameter(Mandatory = $true)][string]$Work)

Set-StrictMode -Version 3
# Programs are judged by their exit codes: with 'Stop', PowerShell 5.1 ends at their first line on stderr
$ErrorActionPreference = 'Continue'
$Source = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).ProviderPath
$Clone = Join-Path $Work 'home\website'
$Note = Join-Path $Clone '.git\studio-update'
$Port = '8896'
$env:STUDIO_HOME = Join-Path $Work 'home'
$env:STUDIO_PORT = $Port
$env:STUDIO_SHUTDOWN_TOKEN = 'c' * 64
$script:Studio = $null

function Assert([bool]$Fine, [string]$Text) {
    if ($Fine) { Write-Host "ok:   $Text"; return }
    Write-Host "FAIL: $Text"
    foreach ($f in 'update.log', 'start.out', 'start.err') { Get-Content (Join-Path $Work $f) -ErrorAction SilentlyContinue }
    if ($script:Studio -and -not $script:Studio.HasExited) { & taskkill.exe /T /F /PID $script:Studio.Id | Out-Null }
    exit 1
}

function Invoke-Git([string[]]$Arguments) {
    & git.exe -c user.name=Test -c user.email=test@example.invalid @Arguments
    if ($LASTEXITCODE -ne 0) { Assert $false "git $($Arguments -join ' ')" }
}

function Set-Release([string]$Version, [string]$Lock) {
    $project = Join-Path $Work 'seed\server\pyproject.toml'
    $text = [IO.File]::ReadAllText($project) -replace '(?m)^version = ".*"', "version = `"$Version`""
    [IO.File]::WriteAllText($project, $text)
    # uv.lock names the version of the server too. Without that, `uv sync` would change the file in the clone
    $locked = Join-Path $Work 'seed\server\uv.lock'
    if (-not $Lock) { $Lock = [IO.File]::ReadAllText($locked) -replace '(name = "studio-server"\s+version = )".*?"', "`$1`"$Version`"" }
    [IO.File]::WriteAllText($locked, $Lock)
    Invoke-Git @('-C', (Join-Path $Work 'seed'), 'commit', '--quiet', '-am', "Release $Version")
    Invoke-Git @('-C', (Join-Path $Work 'seed'), 'tag', "v$Version")
}

function Invoke-Setup([string[]]$Arguments) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Clone 'setup.ps1') @Arguments *> (Join-Path $Work 'update.log')
    return $LASTEXITCODE
}

function Get-RunningVersion {
    try { return (Invoke-RestMethod "http://127.0.0.1:$Port/api/status").version } catch { return '' }
}

function Start-Studio([string]$Expected) {
    $script:Studio = Start-Process powershell -PassThru `
        -ArgumentList '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$(Join-Path $Clone 'start.ps1')`"" `
        -RedirectStandardOutput (Join-Path $Work 'start.out') -RedirectStandardError (Join-Path $Work 'start.err')
    $null = $script:Studio.Handle
    for ($i = 0; $i -lt 300 -and -not (Get-RunningVersion) -and -not $script:Studio.HasExited; $i++) { Start-Sleep -Seconds 1 }
    Assert ((Get-RunningVersion) -eq $Expected) "Studio starts as $Expected"
}

function Stop-Studio {
    Invoke-WebRequest -UseBasicParsing -Method Post -Headers @{ 'X-Studio-Shutdown-Token' = $env:STUDIO_SHUTDOWN_TOKEN } `
        "http://127.0.0.1:$Port/api/app/shutdown" | Out-Null
    Assert ($script:Studio.WaitForExit(30000)) 'Studio stops'
}

function Get-Note {
    if (Test-Path -LiteralPath $Note) { return ([IO.File]::ReadAllText($Note)).Trim() }
    return ''
}

New-Item -ItemType Directory -Force -Path (Join-Path $Work 'home') | Out-Null
Invoke-Git @('clone', '--quiet', $Source, (Join-Path $Work 'seed'))
Set-Release '9.0.0' ''
Set-Release '9.0.1' ''
Set-Release '9.0.2' 'this is no lock file'
Invoke-Git @('clone', '--quiet', (Join-Path $Work 'seed'), $Clone)
Invoke-Git @('-C', $Clone, '-c', 'advice.detachedHead=false', 'checkout', '--quiet', 'refs/tags/v9.0.0')
Assert ((Invoke-Setup @('-Models', 'none')) -eq 0) 'setup.ps1 -Models none'

Start-Studio '9.0.0'
Assert ((Invoke-Setup @('-Update', '-Tag', 'v9.0.1', '-Yes')) -eq 0) 'the update works while Studio runs'
Assert ((Get-Content (Join-Path $Work 'update.log')) -contains '::done v9.0.1') 'it says that it is done'
Assert ((Get-Note) -eq 'v9.0.1 v9.0.0 ready') 'the last step waits for the next start'
Assert ((Get-RunningVersion) -eq '9.0.0') 'the running Studio still answers'
Stop-Studio
Start-Studio '9.0.1'
Assert ((Get-Note) -eq '') 'nothing is left to do'
Stop-Studio

Assert ((Invoke-Setup @('-Update', '-Tag', 'v9.0.2', '-Yes')) -eq 7) 'a release that cannot be installed ends with 7'
Assert ((Get-Note) -eq 'v9.0.2 v9.0.1') 'the update is open'
Start-Studio '9.0.1'
Assert ((Get-Note) -eq 'v9.0.2 v9.0.1 failed') 'the start went back by itself'
Stop-Studio
Write-Host 'setup.ps1 -Update test ok'
exit 0
