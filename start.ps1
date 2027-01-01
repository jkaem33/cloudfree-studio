#Requires -Version 5.1
<#
.SYNOPSIS
Start Cloudfree Studio on Windows: build the interface if needed, then the server.

.DESCRIPTION
Cloudfree Studio runs only on this computer (http://localhost:8790, bound to 127.0.0.1 and ::1),
without a login. The server prints the address and the state of the image engine
(stable-diffusion.cpp on Windows). Stop it with Ctrl+C.

Run .\setup.ps1 once before the first start. If PowerShell refuses to run scripts:
  powershell -ExecutionPolicy Bypass -File .\start.ps1

The Cloudfree Studio desktop app starts this script itself (no console window): it must never
ask anything, and it exits with a non-zero code when something is missing. STUDIO_HOME,
STUDIO_PORT and STUDIO_SHUTDOWN_TOKEN are passed on to the server unchanged.
This file is ASCII only on purpose: Windows PowerShell 5.1 misreads UTF-8 files without a BOM.
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [switch]$Help
)

Set-StrictMode -Version 3
$ErrorActionPreference = 'Stop'
$global:LASTEXITCODE = 0

if ($Help) {
    Write-Host 'Start Cloudfree Studio: powershell -ExecutionPolicy Bypass -File .\start.ps1  (then open http://localhost:8790; Ctrl+C stops it)'
    Write-Host 'First run .\setup.ps1 once. Options are environment variables, see docs\INSTALL.md.'
    exit 0
}

$Repo = $PSScriptRoot
# UTF-8 for Python everywhere (paths and German texts); unbuffered, so the desktop app's log
# shows the server lines at once
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }

# Output to a file or pipe (desktop app): merge stderr into stdout as plain text, because
# Windows PowerShell 5.1 would wrap every stderr line of a program in an error record.
$script:Redirected = $false
try { $script:Redirected = [Console]::IsOutputRedirected -or [Console]::IsErrorRedirected } catch { $script:Redirected = $true }

function Write-Problem([string]$Text) {
    [Console]::Error.WriteLine("Error: $Text")
}

function Invoke-Tool {
    # Runs a program in a folder and leaves its exit code in $LASTEXITCODE.
    param([string]$Exe, [string[]]$Arguments = @(), [string]$Dir = '')
    $ErrorActionPreference = 'Continue'
    if ($Dir) { Push-Location -LiteralPath $Dir }
    try {
        if ($script:Redirected) {
            & $Exe @Arguments 2>&1 | ForEach-Object { "$_" } | Out-Host
        } else {
            & $Exe @Arguments
        }
    } finally {
        if ($Dir) { Pop-Location }
    }
}

function Find-Tool {
    param([string]$Name, [string[]]$Candidates = @())
    $cmd = Get-Command -Name $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd) { return $cmd.Path }
    foreach ($c in $Candidates) {
        if ($c -and (Test-Path -LiteralPath $c -PathType Leaf)) { return $c }
    }
    return $null
}

function Test-WebChanged([string]$WebDir, [datetime]$Stamp) {
    # Like start.sh: any file in web\ newer than the built index.html, except node_modules and tools
    foreach ($item in Get-ChildItem -LiteralPath $WebDir -Force) {
        if ($item.PSIsContainer) {
            if ($item.Name -eq 'node_modules' -or $item.Name -eq 'tools') { continue }
            $newer = Get-ChildItem -LiteralPath $item.FullName -Recurse -File -Force -ErrorAction SilentlyContinue |
                Where-Object { $_.LastWriteTimeUtc -gt $Stamp -and $_.FullName -notmatch '\\node_modules\\' } |
                Select-Object -First 1
            if ($newer) { return $true }
        } elseif ($item.LastWriteTimeUtc -gt $Stamp) {
            return $true
        }
    }
    return $false
}

function Test-PackagesOld([string]$WebDir) {
    # npm writes the hidden file at the end of an installation: older than the lock file means that the packages
    # belong to an earlier release (an update that stopped before this step)
    $done = Join-Path $WebDir 'node_modules\.package-lock.json'
    if (-not (Test-Path -LiteralPath $done -PathType Leaf)) { return $true }
    $lock = Join-Path $WebDir 'package-lock.json'
    return (Get-Item -LiteralPath $lock).LastWriteTimeUtc -gt (Get-Item -LiteralPath $done -Force).LastWriteTimeUtc
}

$uvCandidates = @((Join-Path $HOME '.local\bin\uv.exe'), (Join-Path $HOME '.cargo\bin\uv.exe'))
$uv = Find-Tool 'uv.exe' $uvCandidates
if (-not $uv) {
    Write-Problem "'uv' is missing. Install it with: winget install --id=astral-sh.uv -e  (then run .\setup.ps1)"
    exit 1
}

# ---- An update that did not get to its end --------------------------------
# setup.ps1 leaves this file while it exchanges the files. It completes the update now or goes back to the release before
# it. Then the start script of that release takes over. (The word "failed": it already went back.)
$openUpdate = Join-Path $Repo '.git\studio-update'
if ((Test-Path -LiteralPath $openUpdate -PathType Leaf) -and
    -not (Select-String -LiteralPath $openUpdate -Pattern 'failed' -SimpleMatch -Quiet)) {
    try { & (Join-Path $Repo 'setup.ps1') -Update -Finish } catch { Write-Problem "$_"; $global:LASTEXITCODE = 1 }
    if ($LASTEXITCODE -eq 9) { exit 1 }
    if ($LASTEXITCODE -eq 0) {
        & $PSCommandPath
        exit $LASTEXITCODE
    }
}

# ---- Frontend (web\ -> server\static) -------------------------------------
$webDir = Join-Path $Repo 'web'
if (Test-Path -LiteralPath (Join-Path $webDir 'package.json') -PathType Leaf) {
    $programFiles = [Environment]::GetEnvironmentVariable('ProgramFiles')
    $npmCandidates = @()
    if ($programFiles) { $npmCandidates += (Join-Path $programFiles 'nodejs\npm.cmd') }
    # npm.cmd, not npm.ps1: the .ps1 wrapper is blocked under some execution policies
    $npm = Find-Tool 'npm.cmd' $npmCandidates
    if (-not $npm) {
        Write-Problem "'npm' is missing (install Node.js 20 or newer: winget install --id=OpenJS.NodeJS.LTS -e)."
        exit 1
    }
    $index = Join-Path $Repo 'server\static\index.html'
    $keepInterface = $false
    if (Test-PackagesOld $webDir) {
        Write-Host 'Installing interface dependencies ...'
        Invoke-Tool $npm @('ci', '--no-fund', '--no-audit', '--loglevel=error') $webDir
        if ($LASTEXITCODE -ne 0) {
            if (-not (Test-Path -LiteralPath $index -PathType Leaf)) { Write-Problem 'npm ci failed (see above). Run .\setup.ps1'; exit 1 }
            Write-Host 'Note: the packages of the interface could not be installed. Studio starts with the interface it has.'
            $keepInterface = $true
        }
    }
    $needsBuild = -not $keepInterface
    if ($needsBuild -and (Test-Path -LiteralPath $index -PathType Leaf)) {
        $stamp = (Get-Item -LiteralPath $index).LastWriteTimeUtc
        $needsBuild = Test-WebChanged $webDir $stamp
    }
    if ($needsBuild) {
        Write-Host 'Building the interface ...'
        Invoke-Tool $npm @('run', 'build') $webDir
        if ($LASTEXITCODE -ne 0) { Write-Problem 'Building the interface failed (see above).'; exit 1 }
    }
} else {
    Write-Host 'Note: web\ is missing - only the API runs.'
}

# ---- Python environment and server ----------------------------------------
$serverDir = Join-Path $Repo 'server'
Invoke-Tool $uv @('sync', '--frozen', '--quiet') $serverDir
if ($LASTEXITCODE -ne 0) { Write-Problem 'uv sync failed (see above). Run .\setup.ps1'; exit 1 }

# In the foreground (no Start-Process, no new window): the desktop app keeps the whole process
# tree in its Job object, and Ctrl+C in a console reaches the server directly.
Invoke-Tool $uv @('run', '--quiet', 'studio-server') $serverDir
# The server's exit code is passed on unchanged: 75 means "restart requested" (after an update
# from the app), and the desktop app starts the server again on it.
exit $LASTEXITCODE
