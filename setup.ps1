#Requires -Version 5.1
<#
.SYNOPSIS
Set up Cloudfree Studio on Windows: check the system and the tools, install the dependencies,
then download the engines and models for this computer from the model catalog and verify them
by sha256. Safe to run again: anything present is skipped, interrupted downloads resume.

.DESCRIPTION
  .\setup.ps1                        recommended models for this computer (asks first)
  .\setup.ps1 -Models minimal        only the smallest chat model that runs here
  .\setup.ps1 -Models none           runtime only; choose the models later in the app (Models)
  .\setup.ps1 -Models ID,ID          exactly these catalog entries (see -List), plus their engines
  .\setup.ps1 -Models all            everything in the catalog that runs here
  .\setup.ps1 -NoExtras              without knowledge and upscaling
  .\setup.ps1 -AcceptLicenses        all licenses of the chosen models count as read and accepted
  .\setup.ps1 -List                  show the catalog for this computer (* = recommended)
  .\setup.ps1 -Verify                download nothing, verify what is installed (sha256 of every file)
  .\setup.ps1 -Update                update a git install to the latest release (asks first)
  .\setup.ps1 -Update -Tag vX.Y.Z    to exactly this release; -Yes skips the question
  .\setup.ps1 -Help                  this help

If PowerShell refuses to run scripts, start it like this (changes no system setting):
  powershell -ExecutionPolicy Bypass -File .\setup.ps1

Where: STUDIO_HOME (default %LOCALAPPDATA%\CloudfreeStudio) with data\, media\, models\, engine\.
The catalog with every file, size and sha256 is server\src\studio_server\catalog.json; the same
Python code as in setup.sh and in the app picks and downloads the files (studio_server.model_setup).
Only setup and downloads started in the app use the network. Studio itself runs offline.
This file is ASCII only on purpose: Windows PowerShell 5.1 misreads UTF-8 files without a BOM.
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [string[]]$Models = @(),
    [switch]$NoExtras,
    [switch]$Verify,
    [switch]$AcceptLicenses,
    [switch]$List,
    [switch]$Help,
    [switch]$Update,
    [string]$Tag = '',
    [switch]$Yes,
    [switch]$Finish,   # only for start.ps1: -Update -Finish
    # setup.sh style options (--models X, --no-extras, ...) for people and agents used to it
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest = @()
)

Set-StrictMode -Version 3
$ErrorActionPreference = 'Stop'
$global:LASTEXITCODE = 0

$Repo = $PSScriptRoot
$Usage = @'
Set up Cloudfree Studio on Windows (PowerShell 5.1 or later, no admin rights needed).

  .\setup.ps1                        recommended models for this computer (asks first)
  .\setup.ps1 -Models minimal        only the smallest chat model that runs here
  .\setup.ps1 -Models none           runtime only; choose the models later in the app (Models)
  .\setup.ps1 -Models ID,ID          exactly these catalog entries (see -List), plus their engines
  .\setup.ps1 -Models all            everything in the catalog that runs here
  .\setup.ps1 -NoExtras              without knowledge and upscaling
  .\setup.ps1 -AcceptLicenses        all licenses of the chosen models count as read and accepted
  .\setup.ps1 -List                  show the catalog for this computer (* = recommended)
  .\setup.ps1 -Verify                download nothing, verify what is installed (sha256 of every file)
  .\setup.ps1 -Update                update a git install to the latest release (asks first)
  .\setup.ps1 -Update -Tag vX.Y.Z    to exactly this release; -Yes skips the question
  .\setup.ps1 -Help                  this help

If PowerShell refuses to run scripts:  powershell -ExecutionPolicy Bypass -File .\setup.ps1

-Update works only in a git checkout that sits exactly on a release tag and has no local changes:
git fetch --tags, checkout of the release, uv sync --frozen, npm ci and the interface build. Data,
media, models and engines are never touched. Restart Studio afterwards. An update that stopped
halfway goes on with the same command; the next start finishes it too, or goes back.

Where: STUDIO_HOME (default %LOCALAPPDATA%\CloudfreeStudio). The model catalog with every file,
size and sha256 is server\src\studio_server\catalog.json. Only setup and downloads started in the
app use the network; Studio itself runs offline.
'@

# ---------------------------------------------------------------- output
# Only the markers are colored, the text keeps the console's own color (light and dark themes)
function Write-Step([string]$Text) { Write-Host ''; Write-Host '==> ' -ForegroundColor Cyan -NoNewline; Write-Host $Text }
function Write-Ok([string]$Text) { Write-Host '  ok ' -ForegroundColor Green -NoNewline; Write-Host $Text }
function Write-Note([string]$Text) { Write-Host '  !  ' -ForegroundColor Yellow -NoNewline; Write-Host $Text }
function Write-Fail([string]$Text) {
    Write-Host "  x  $Text" -ForegroundColor Red
    $script:Errors++
}
function Stop-Setup([string]$Text, [int]$Code = 1) {
    Write-Host ''
    Write-Host "Error: $Text" -ForegroundColor Red
    exit $Code
}
$script:Errors = 0

# ---------------------------------------------------------------- options
$ModelSpec = (@($Models) | Where-Object { $_ }) -join ','
# Any option besides -Update/-Tag/-Yes (those cannot be combined with -Update)
$OtherOptions = [bool]($ModelSpec -or $NoExtras -or $Verify -or $AcceptLicenses -or $List)
$CalledWith = ''
foreach ($pair in $PSBoundParameters.GetEnumerator()) {
    if ($pair.Key -eq 'Rest') { $CalledWith += " $($pair.Value -join ' ')" }
    elseif ($pair.Value -is [switch]) { $CalledWith += " -$($pair.Key)" }
    else { $CalledWith += " -$($pair.Key) $($pair.Value -join ',')" }
}
for ($i = 0; $i -lt $Rest.Count; $i++) {
    $arg = $Rest[$i]
    switch -Regex ($arg) {
        '^--models=(.+)$' { $ModelSpec = $Matches[1]; $OtherOptions = $true; continue }
        '^--models$' {
            if ($i + 1 -ge $Rest.Count) { Write-Host '--models needs a value (see .\setup.ps1 -Help)'; exit 2 }
            $i++
            $ModelSpec = $Rest[$i]
            $OtherOptions = $true
            continue
        }
        '^--(no-extras|ohne-extras)$' { $NoExtras = [switch]$true; $OtherOptions = $true; continue }
        '^--(verify|pruefen)$' { $Verify = [switch]$true; $OtherOptions = $true; continue }
        '^--accept-licenses$' { $AcceptLicenses = [switch]$true; $OtherOptions = $true; continue }
        '^--list$' { $List = [switch]$true; $OtherOptions = $true; continue }
        '^--update$' { $Update = [switch]$true; continue }
        '^--tag=(.+)$' { $Tag = $Matches[1]; continue }
        '^--tag$' {
            if ($i + 1 -ge $Rest.Count) { Write-Host '--tag needs a value such as v2.1.0 (see .\setup.ps1 -Help)'; exit 2 }
            $i++
            $Tag = $Rest[$i]
            continue
        }
        '^(--yes|-y)$' { $Yes = [switch]$true; continue }
        '^--finish$' { $Finish = [switch]$true; continue }
        '^(--help|-h|/\?|--hilfe)$' { $Help = [switch]$true; continue }
        default { Write-Host "Unknown option: $arg (see .\setup.ps1 -Help)"; exit 2 }
    }
}
if ($Help) { Write-Host $Usage; exit 0 }

# ---------------------------------------------------------------- helpers
# Is our own output going to a file or a pipe (desktop app, CI)? Then native stderr is merged
# into stdout as plain text: Windows PowerShell 5.1 would otherwise wrap every stderr line of
# uv or npm in an error record (and stop the script under $ErrorActionPreference = 'Stop').
$script:Redirected = $false
try { $script:Redirected = [Console]::IsOutputRedirected -or [Console]::IsErrorRedirected } catch { $script:Redirected = $true }
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
$env:PYTHONUTF8 = '1'

function Invoke-Tool {
    # Runs a program in a folder and leaves its exit code in $LASTEXITCODE. Never throws for
    # output on stderr; the caller checks the exit code.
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

function Get-ToolOutput {
    # Runs a short probe and returns its stdout lines (stderr is dropped). $LASTEXITCODE is set.
    param([string]$Exe, [string[]]$Arguments = @(), [string]$Dir = '')
    $ErrorActionPreference = 'Continue'
    if ($Dir) { Push-Location -LiteralPath $Dir }
    try {
        $out = & $Exe @Arguments 2>$null
        if ($null -eq $out) { return @() }
        return @($out | ForEach-Object { "$_" })
    } catch {
        $global:LASTEXITCODE = 1
        return @()
    } finally {
        if ($Dir) { Pop-Location }
    }
}

function Find-Tool {
    # A program on PATH, else in one of the usual install folders (a fresh install is not yet
    # on the PATH of an open window). Returns the full path or $null.
    param([string]$Name, [string[]]$Candidates = @())
    $cmd = Get-Command -Name $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd) { return $cmd.Path }
    foreach ($c in $Candidates) {
        if ($c -and (Test-Path -LiteralPath $c -PathType Leaf)) { return $c }
    }
    return $null
}

function Get-EnvValue([string]$Name) { return [Environment]::GetEnvironmentVariable($Name) }

function Join-EnvPath([string]$Name, [string]$Child) {
    # %Name%\Child, or $null when the variable is not set
    $base = Get-EnvValue $Name
    if (-not $base) { return $null }
    return (Join-Path $base $Child)
}

function Get-NvidiaMajor([string]$Driver) {
    # nvidia-smi says "566.36"; Windows (Win32_VideoController) says "32.0.15.6636" for the same
    # driver: its last five digits are the NVIDIA version. Returns 0 when unknown.
    if ($Driver -match '^\d+\.\d+\.(\d+)\.(\d+)$') {
        $digits = $Matches[1] + $Matches[2].PadLeft(4, '0')
        if ($digits.Length -ge 5) { return [int]$digits.Substring($digits.Length - 5, 3) }
        return 0
    }
    if ($Driver -match '^(\d+)\.') { return [int]$Matches[1] }
    return 0
}

function Get-DefaultHome {
    # The same rule as platform_support.default_home(), setup.sh and the desktop app.
    $base = Get-EnvValue 'LOCALAPPDATA'
    if (-not $base) { $base = Join-Path $HOME 'AppData\Local' }
    return (Join-Path $base 'CloudfreeStudio')
}

function Get-StudioHome {
    $explicit = Get-EnvValue 'STUDIO_HOME'
    if (-not $explicit) { return (Get-DefaultHome) }
    if ($explicit.StartsWith('~')) { $explicit = $HOME + $explicit.Substring(1) }
    return $explicit
}

function Get-Gpus {
    # Graphics cards for the summary. The build choice itself (CUDA, Vulkan or CPU) is made by
    # the shared Python code (hardware.llama_build, catalog.sdcpp_build) in step 4.
    $gpus = @()
    $smi = Find-Tool 'nvidia-smi.exe' @(
        (Join-EnvPath 'SystemRoot' 'System32\nvidia-smi.exe'),
        (Join-EnvPath 'ProgramFiles' 'NVIDIA Corporation\NVSMI\nvidia-smi.exe'))
    if ($smi) {
        $lines = Get-ToolOutput $smi @('--query-gpu=name,memory.total,driver_version', '--format=csv,noheader,nounits')
        if ($LASTEXITCODE -eq 0) {
            foreach ($line in $lines) {
                $parts = @($line -split ',' | ForEach-Object { $_.Trim() })
                if ($parts.Count -ge 3 -and $parts[0]) {
                    $mib = 0
                    [void][int]::TryParse($parts[1], [ref]$mib)
                    $gpus += [pscustomobject]@{ Name = $parts[0]; Vendor = 'nvidia'; VramGB = [math]::Round($mib / 1024, 1); Driver = $parts[2] }
                }
            }
        }
    }
    try {
        $controllers = @(Get-CimInstance -ClassName Win32_VideoController -ErrorAction Stop)
    } catch {
        $controllers = @()
    }
    foreach ($c in $controllers) {
        $name = [string]$c.Name
        if (-not $name) { continue }
        $vendor = 'other'
        if ($name -match 'NVIDIA|GeForce|Quadro|RTX') { $vendor = 'nvidia' }
        elseif ($name -match 'AMD|Radeon|Advanced Micro') { $vendor = 'amd' }
        elseif ($name -match 'Intel') { $vendor = 'intel' }
        if ($vendor -eq 'nvidia' -and @($gpus | Where-Object { $_.Vendor -eq 'nvidia' }).Count -gt 0) { continue }
        # AdapterRAM is capped at 4 GB; the server reads the real size from the registry
        $vram = $null
        if ($c.AdapterRAM) { $vram = [math]::Round([double]$c.AdapterRAM / 1GB, 1) }
        $gpus += [pscustomobject]@{ Name = $name; Vendor = $vendor; VramGB = $vram; Driver = [string]$c.DriverVersion }
    }
    return $gpus
}

# ---------------------------------------------------------------- -Update
# Update a git install to a release: the same steps the app's "Update" button runs (the server
# starts `setup.ps1 -Update -Tag <tag> -Yes` and reads the marker lines below). Nothing else:
# no system checks, no model downloads, and data, media, models, engines, hooks and desktop.json
# stay as they are.
# Marker lines on stdout (exact, one per line): "::step fetch|checkout|python|web",
# "::previous <tag>", "::done <tag>", "::uptodate <tag>", "::error <code>".
# Exit codes: 0 updated or already up to date, 2 usage or confirmation needed, 3 local changes,
# 4 not a git checkout / not exactly on a release tag / git missing, 5 fetch failed,
# 6 release tag not found, 7 a dependency or build step failed.
#
# While the files are being exchanged, ".git\studio-update" says so: "<release> <last complete release>".
# With it, the next try does every step again even though the version already fits, and start.ps1 first runs
# `-Update -Finish`: that completes the update or goes back to the last complete release. The word "failed"
# behind the two means that it went back; the app shows it.
#
# Windows neither replaces nor deletes a program that runs, nor the libraries it has loaded. While Studio runs
# (always, when the app updates), its Python packages are therefore only downloaded. The word "ready" behind the
# two says that the next start has only these left to put in place.
$ReleaseTagPattern = '^v[0-9]+\.[0-9]+\.[0-9]+\z'   # \z: $ would accept a line break at the end
$ReleasesUrl = 'https://github.com/jkaem33/cloudfree-studio/releases'

function Write-Marker([string]$Text) { Write-Host $Text }

function Stop-Update([int]$Code, [string]$Text) {
    Write-Host ''
    Write-Host "Error: $Text" -ForegroundColor Red
    Write-Marker "::error $Code"
    exit $Code
}

function Invoke-Git {
    # git in the repo; returns its output lines (stdout and stderr as text) and sets $LASTEXITCODE.
    # Windows PowerShell 5.1 turns stderr lines of a native program into error records: with
    # $ErrorActionPreference = 'Continue' here they are only text, judged by the exit code.
    param([string[]]$Arguments)
    $ErrorActionPreference = 'Continue'
    $out = & $script:GitExe -C $Repo @Arguments 2>&1 | ForEach-Object { "$_" }
    if ($null -eq $out) { return @() }
    return @($out)
}

function Get-ReleaseVersion([string]$TagName) {
    # v2.1.0 -> [version] 2.1.0, anything else -> $null
    if ($TagName -match $ReleaseTagPattern) { return [version]$TagName.Substring(1) }
    return $null
}

function Get-UvProblem([string]$UvExe, [string]$Project) {
    # The text of a pyproject.toml -> 'MINIMUM or later required (found VERSION)' if uv is older, else ''
    if ($Project -notmatch '(?m)^required-version = ">=(\d+\.\d+(\.\d+)?)"') { return '' }
    $need = $Matches[1]
    if (($need -split '\.').Count -eq 2) { $need = "$need.0" }
    $line = @(Get-ToolOutput $UvExe @('--version'))
    if ($line.Count -eq 0 -or $line[0] -notmatch '^uv (\d+\.\d+\.\d+)') { return '' }
    $have = $Matches[1]
    if ([version]$have -lt [version]$need) { return "$need or later required (found $have)" }
    return ''
}

function Get-HighestRelease([string[]]$Tags) {
    $best = $null
    $bestVersion = $null
    foreach ($t in $Tags) {
        $v = Get-ReleaseVersion ("$t".Trim())
        if ($null -ne $v -and ($null -eq $bestVersion -or $v -gt $bestVersion)) {
            $best = "$t".Trim()
            $bestVersion = $v
        }
    }
    return $best
}

function Read-OpenUpdate {
    # Is an update not finished? Sets $script:NoteFile, $script:OpenTarget and $script:OpenPrevious ('' = none), and
    # $script:OnlyPackages.
    $script:NoteFile = Join-Path (@(Invoke-Git @('rev-parse', '--absolute-git-dir'))[0]) 'studio-update'
    $script:OpenTarget = ''
    $script:OpenPrevious = ''
    $script:OnlyPackages = $false
    if (-not (Test-Path -LiteralPath $script:NoteFile -PathType Leaf)) { return }
    $words = @([IO.File]::ReadAllText($script:NoteFile).Trim() -split '\s+')
    if ($words.Count -lt 2 -or $words[0] -notmatch $ReleaseTagPattern -or $words[1] -notmatch $ReleaseTagPattern) { return }
    if ($words.Count -eq 2 -or $words[2] -eq 'ready') {
        $script:OpenTarget = $words[0]
        $script:OpenPrevious = $words[1]
        $script:OnlyPackages = $words.Count -gt 2
    }
}

function Save-OpenUpdate([string]$Text) { [IO.File]::WriteAllText($script:NoteFile, "$Text`n") }

function Remove-OpenUpdate { Remove-Item -LiteralPath $script:NoteFile -Force -ErrorAction SilentlyContinue }

function Test-StudioRunning {
    $exe = Join-Path $Repo 'server\.venv\Scripts\studio-server.exe'
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { return $false }
    try {
        [IO.File]::Open($exe, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None).Dispose()
        return $false
    } catch [System.IO.IOException] {
        return $true   # in use
    } catch {
        return $false  # not allowed to write there: uv says so
    }
}

function Install-Release([string]$TagName, [string]$UvExe, [switch]$OnlyPackages) {
    # The files, the packages and the interface of a release. $script:InstallCode is 0 when all of it worked,
    # otherwise the exit code; $script:InstallProblem then says what did not. $script:Postponed: Studio runs, the next start
    # puts the packages in place. (Not a return value: the output of the programs would be part of it.)
    $script:InstallCode = 7
    $script:InstallProblem = ''
    $script:Postponed = $false
    # refs/tags/, because a local branch may have the same name
    $checkoutOut = @(Invoke-Git @('-c', 'advice.detachedHead=false', 'checkout', '--quiet', "refs/tags/$TagName"))
    if ($LASTEXITCODE -ne 0) {
        foreach ($line in $checkoutOut) { Write-Host "  $line" }
        $script:InstallCode = 3
        $script:InstallProblem = "git checkout $TagName failed (files in the way are listed above)."
        return
    }
    Write-Ok "Checked out $TagName"

    Write-Marker '::step python'
    if (-not $UvExe) { $script:InstallProblem = 'uv is missing.'; return }
    $serverDir = Join-Path $Repo 'server'
    $script:Postponed = Test-StudioRunning
    if ($script:Postponed) {
        $spare = Join-Path ([IO.Path]::GetTempPath()) "cloudfree-update-$PID"
        $env:UV_PROJECT_ENVIRONMENT = $spare
        try {
            Invoke-Tool $UvExe @('sync', '--frozen') $serverDir
        } finally {
            Remove-Item Env:UV_PROJECT_ENVIRONMENT -ErrorAction SilentlyContinue
        }
        $syncCode = $LASTEXITCODE
        Remove-Item -LiteralPath $spare -Recurse -Force -ErrorAction SilentlyContinue
        if ($syncCode -ne 0) { $script:InstallProblem = 'uv sync failed (see above).'; return }
        Write-Ok 'Python packages downloaded'
    } else {
        for ($try = 1; $true; $try++) {
            Invoke-Tool $UvExe @('sync', '--frozen') $serverDir
            if ($LASTEXITCODE -eq 0) { break }
            # At a restart, helpers of the Studio that just ended may still hold a file for a moment
            if (-not $Finish -or $try -ge 3) { $script:InstallProblem = 'uv sync failed (see above).'; return }
            Start-Sleep -Seconds 3
        }
        Write-Ok 'Python environment (server\.venv)'
    }
    if ($OnlyPackages) { $script:InstallCode = 0; return }

    Write-Marker '::step web'
    $npmExe = Find-Tool 'npm.cmd' @((Join-EnvPath 'ProgramFiles' 'nodejs\npm.cmd'))
    if (-not $npmExe) { $script:InstallProblem = 'npm is missing.'; return }
    $webDir = Join-Path $Repo 'web'
    Invoke-Tool $npmExe @('ci', '--no-fund', '--no-audit', '--loglevel=error') $webDir
    if ($LASTEXITCODE -ne 0) { $script:InstallProblem = 'npm ci failed (see above).'; return }
    Invoke-Tool $npmExe @('run', 'build', '--silent') $webDir
    if ($LASTEXITCODE -ne 0) { $script:InstallProblem = 'Building the interface failed (see above).'; return }
    Write-Ok 'Interface built (server\static)'
    $script:InstallCode = 0
}

function Complete-Update {
    # For start.ps1, before Studio starts: complete an open update, or go back. Exit code 0: start.ps1 starts again
    # from the beginning; 9: Studio still runs; anything else: nothing to do or nothing worked, and Studio starts with what is there.
    $env:GIT_TERMINAL_PROMPT = '0'
    $script:GitExe = Find-Tool 'git.exe' @((Join-EnvPath 'ProgramFiles' 'Git\cmd\git.exe'))
    if (-not $script:GitExe) { exit 1 }
    Read-OpenUpdate
    if (-not $script:OpenTarget) { exit 1 }
    $changes = (@(Invoke-Git @('status', '--porcelain', '--untracked-files=no')) -join '').Trim()
    $atHead = @(Invoke-Git @('tag', '--points-at', 'HEAD'))
    if ($changes -or -not ($atHead -contains $script:OpenTarget -or $atHead -contains $script:OpenPrevious)) {
        Remove-OpenUpdate   # somebody goes on with git: the update is theirs now
        exit 1
    }
    for ($i = 0; Test-StudioRunning; $i++) {
        if ($i -ge 10) {
            Write-Note 'Cloudfree Studio is still running. Close it, then start it again: the update is finished then.'
            exit 9
        }
        Start-Sleep -Seconds 1
    }
    Write-Step "Finishing the update to $($script:OpenTarget)"
    $uvExe = Find-Tool 'uv.exe' @((Join-Path $HOME '.local\bin\uv.exe'), (Join-Path $HOME '.cargo\bin\uv.exe'))
    Install-Release $script:OpenTarget $uvExe -OnlyPackages:$script:OnlyPackages
    if ($script:InstallCode -eq 0) { Remove-OpenUpdate; exit 0 }
    if ($script:OpenTarget -eq $script:OpenPrevious) { exit 7 }
    Write-Note "$($script:InstallProblem) Going back to $($script:OpenPrevious)."
    Install-Release $script:OpenPrevious $uvExe
    if ($script:InstallCode -ne 0) { exit 7 }
    Save-OpenUpdate "$($script:OpenTarget) $($script:OpenPrevious) failed"
    exit 0
}

function Invoke-Update {
    $env:GIT_TERMINAL_PROMPT = '0'   # never wait for a password prompt (the app has no terminal)
    Write-Step 'Updating Cloudfree Studio'

    # 1. a git checkout, exactly on a release tag, without local changes
    $script:GitExe = Find-Tool 'git.exe' @((Join-EnvPath 'ProgramFiles' 'Git\cmd\git.exe'))
    if (-not $script:GitExe) { Stop-Update 4 "git is missing. Install git, or download the new release from $ReleasesUrl" }
    if (-not (Test-Path -LiteralPath (Join-Path $Repo '.git'))) {
        Stop-Update 4 "$Repo is not a git checkout. Download the new release from $ReleasesUrl"
    }
    $atHead = @(Invoke-Git @('tag', '--points-at', 'HEAD'))
    $current = $null
    if ($LASTEXITCODE -eq 0) { $current = Get-HighestRelease $atHead }
    if (-not $current) { Stop-Update 4 'This is a development checkout (not exactly on a release tag): update with git yourself.' }
    $previous = $current
    Read-OpenUpdate
    if ($script:OpenTarget) {
        $previous = $script:OpenPrevious   # the last release that was complete
        Write-Note "The update to $($script:OpenTarget) did not get to its end. This goes on with it."
    }
    $changes = @(Invoke-Git @('status', '--porcelain', '--untracked-files=no'))
    if ($LASTEXITCODE -ne 0) { Stop-Update 4 "git status failed in $Repo." }
    if ((($changes | Where-Object { $_ }) -join '').Trim()) {
        foreach ($line in $changes) { Write-Host "  $line" }
        Stop-Update 3 "$Repo has local changes (listed above). Commit, stash or undo them first."
    }
    Write-Ok "Installed: $current"
    Write-Marker "::previous $previous"

    # 2. fetch the release tags (the only network access of this step)
    Write-Marker '::step fetch'
    $fetchOut = @(Invoke-Git @('fetch', '--quiet', '--tags', 'origin'))
    # An open update names a release that is already here: going on or back must not depend on the network
    if ($LASTEXITCODE -ne 0 -and -not ($script:OpenTarget -and $Tag)) {
        foreach ($line in $fetchOut) { Write-Host "  $line" }
        Stop-Update 5 'git fetch failed (offline, or origin is not reachable).'
    }
    if ($Tag) {
        $target = $Tag
        [void](Invoke-Git @('rev-parse', '--quiet', '--verify', "refs/tags/$target^{commit}"))
        if ($LASTEXITCODE -ne 0) { Stop-Update 6 "Release $target was not found in origin." }
    } else {
        $target = Get-HighestRelease @(Invoke-Git @('tag', '--list', 'v*'))
        if (-not $target) { Stop-Update 6 'No release tag was found in origin.' }
        if (-not $script:OpenTarget -and (Get-ReleaseVersion $target) -le (Get-ReleaseVersion $current)) {
            Write-Ok "Already up to date ($current is the latest release)."
            Write-Marker "::uptodate $current"
            return
        }
    }
    if ($target -eq $current -and -not $script:OpenTarget) {
        Write-Ok "Already at $current."
        Write-Marker "::uptodate $current"
        return
    }

    # 3. ask (the app passes -Yes after its own confirmation)
    if (-not $Yes) {
        $interactive = $true
        try { $interactive = -not [Console]::IsInputRedirected } catch { $interactive = $false }
        if (-not $interactive) {
            Stop-Update 2 "Update from $previous to $target needs a confirmation: run it in a PowerShell window or add -Yes."
        }
        $answer = Read-Host "  Update Cloudfree Studio from $previous to $target? Chats, images and models are not touched. [y/N]"
        if ("$answer".Trim() -notmatch '^(y|yes|j|ja)$') {
            Write-Note 'Nothing changed.'
            Write-Marker '::error 2'
            exit 2
        }
    }

    # uv refuses an older version only after the checkout, and Studio would then not start
    $uvExe = Find-Tool 'uv.exe' @((Join-Path $HOME '.local\bin\uv.exe'), (Join-Path $HOME '.cargo\bin\uv.exe'))
    if ($uvExe) {
        $uvProblem = Get-UvProblem $uvExe ((Invoke-Git @('show', "refs/tags/${target}:server/pyproject.toml")) -join "`n")
        if ($uvProblem) { Stop-Update 7 "uv $uvProblem. Nothing was changed. Update uv first: winget upgrade --id=astral-sh.uv -e, or uv self update." }
    }

    # 4. the release itself. A checkout that files stand in the way of fails without touching anything.
    Write-Marker '::step checkout'
    Save-OpenUpdate "$target $previous"
    Install-Release $target $uvExe
    if ($script:InstallCode -eq 3) {
        if ($script:OpenTarget) { Save-OpenUpdate "$($script:OpenTarget) $($script:OpenPrevious)" } else { Remove-OpenUpdate }
        Stop-Update 3 $script:InstallProblem
    }
    if ($script:InstallCode -ne 0) {
        Stop-Update 7 "$($script:InstallProblem) Try again with .\setup.ps1 -Update -Tag $target -Yes. To go back: .\setup.ps1 -Update -Tag $previous -Yes"
    }
    if ($script:Postponed) { Save-OpenUpdate "$target $previous ready" } else { Remove-OpenUpdate }

    Write-Marker "::done $target"
    Write-Host ''
    if ($script:Postponed) {
        Write-Host "$target is ready. " -ForegroundColor Green -NoNewline
        Write-Host 'Restart Cloudfree Studio: it puts the last files in place when it starts (powershell -ExecutionPolicy Bypass -File .\start.ps1, or quit and open the app).'
        return
    }
    Write-Host "Updated to $target. " -ForegroundColor Green -NoNewline
    Write-Host 'Restart Cloudfree Studio to use it (powershell -ExecutionPolicy Bypass -File .\start.ps1, or quit and open the app).'
}

if ($Update) {
    if ($OtherOptions) { Write-Host '-Update cannot be combined with other setup options (see .\setup.ps1 -Help)'; exit 2 }
    if ($Tag -and ($Tag -notmatch $ReleaseTagPattern)) {
        Write-Host "-Tag needs a release tag such as v2.1.0 (got: $Tag)"
        Write-Marker '::error 2'
        exit 2
    }
    if ($Finish) { Complete-Update }
    Invoke-Update
    exit 0
} elseif ($Tag -or $Yes -or $Finish) {
    Write-Host '-Tag and -Yes only work together with -Update (see .\setup.ps1 -Help)'
    exit 2
}

# ---------------------------------------------------------------- 1. system
Write-Step 'Checking the system'
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    Stop-Setup 'setup.ps1 is for Windows. On macOS and Linux run ./setup.sh.'
}
$cv = Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction SilentlyContinue
$build = 0
if ($cv -and $cv.PSObject.Properties['CurrentBuildNumber']) { [void][int]::TryParse([string]$cv.CurrentBuildNumber, [ref]$build) }
if ($build -eq 0) { $build = [Environment]::OSVersion.Version.Build }
$release = ''
if ($cv -and $cv.PSObject.Properties['DisplayVersion']) { $release = " $($cv.DisplayVersion)" }
$winName = 'Windows 10'
if ($build -ge 22000) { $winName = 'Windows 11' }
if ($build -lt 10240) { Stop-Setup "Windows 10 or 11 is required (found build $build)." }
$arch = Get-EnvValue 'PROCESSOR_ARCHITEW6432'
if (-not $arch) { $arch = Get-EnvValue 'PROCESSOR_ARCHITECTURE' }
switch ($arch) {
    'AMD64' { $archKey = 'x64' }
    'ARM64' { $archKey = 'arm64' }
    default { Stop-Setup "Cloudfree Studio needs 64-bit Windows on x64 or arm64 (found: $arch)." }
}
Write-Ok "$winName$release (build $build, $archKey), PowerShell $($PSVersionTable.PSVersion)"
if ($build -lt 19045) {
    Write-Note 'Windows 10 before 22H2 (build 19045) has not been tested. Windows Update brings it to 22H2.'
}
if ($archKey -eq 'arm64') {
    Write-Note 'Windows on arm64: everything runs on the processor. Windows 11 translates the image engine from x64, so one image takes many minutes.'
    if ($build -lt 22000) { Write-Note 'Images and video need Windows 11 on arm64. Chat, knowledge and dictation work with this version.' }
}
else {
    Write-Note 'Video and guided pictures are not yet tested on a real PC (see docs\HARDWARE.md).'
}

$ramGB = 0
try {
    $cs = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop
    $ramGB = [int][math]::Round([double]$cs.TotalPhysicalMemory / 1GB)
} catch { }
if ($ramGB -ge 32) { Write-Ok "$ramGB GB of memory" }
elseif ($ramGB -gt 0) { Write-Note "$ramGB GB of memory: the recommendations pick smaller models (see .\setup.ps1 -List)." }
else { Write-Note 'Memory size unknown (the model choice below reads it again).' }

$gpus = @(Get-Gpus)
if ($gpus.Count -eq 0) {
    Write-Note 'No graphics card found: chat and images run on the processor (slow for images).'
}
foreach ($g in $gpus) {
    $vram = ''
    if ($g.VramGB) { $vram = ", $($g.VramGB) GB" }
    $drv = ''
    if ($g.Driver) { $drv = ", driver $($g.Driver)" }
    Write-Ok "Graphics: $($g.Name)$vram$drv"
    $major = 0
    if ($g.Vendor -eq 'nvidia') { $major = Get-NvidiaMajor $g.Driver }
    if ($major -gt 0) {
        if ($major -lt 551) {
            Write-Note 'This NVIDIA driver is too old for the CUDA builds (llama.cpp needs 551+, stable-diffusion.cpp 572+): Studio uses the Vulkan builds. A current driver makes them faster.'
        } elseif ($major -lt 572) {
            Write-Note 'stable-diffusion.cpp uses Vulkan with this NVIDIA driver (its CUDA build needs 572 or newer).'
        }
    }
}

$StudioHome = Get-StudioHome
if (-not [IO.Path]::IsPathRooted($StudioHome)) {
    Stop-Setup "STUDIO_HOME must be a full path such as D:\CloudfreeStudio (found: $StudioHome)."
}
try {
    [void][IO.Directory]::CreateDirectory($StudioHome)
} catch {
    Stop-Setup "Cannot create the data folder $StudioHome ($($_.Exception.Message))."
}
$StudioHome = (Resolve-Path -LiteralPath $StudioHome).ProviderPath
Write-Ok "Data folder (STUDIO_HOME): $StudioHome"
if ($StudioHome.Length -gt 100) {
    Write-Note 'This path is long. Windows limits most paths to 260 characters; a shorter STUDIO_HOME such as D:\CloudfreeStudio avoids problems.'
}
if ($env:USERPROFILE -and -not $StudioHome.StartsWith($env:USERPROFILE.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
    Write-Note 'This folder is outside your user folder: other accounts of this PC can usually read and change what is in it. Studio closes only new folders for chats and pictures. docs/INSTALL.md, step 4, says how to close all of it.'
}
try {
    $drive = New-Object System.IO.DriveInfo -ArgumentList ([IO.Path]::GetPathRoot($StudioHome))
    $freeGB = [int][math]::Floor($drive.AvailableFreeSpace / 1GB)
    Write-Ok "$freeGB GB free on $($drive.Name)"
} catch {
    Write-Note 'Free space unknown (checked again before every download).'
}

# ---------------------------------------------------------------- 2. tools
Write-Step 'Checking the tools'
$winget = Find-Tool 'winget.exe' @()
$missing = $false
$uv = Find-Tool 'uv.exe' @((Join-Path $HOME '.local\bin\uv.exe'), (Join-Path $HOME '.cargo\bin\uv.exe'))
if ($uv) {
    $uvVersion = @(Get-ToolOutput $uv @('--version'))
    $uvText = 'uv'
    if ($uvVersion.Count -gt 0) { $uvText = $uvVersion[0] }
    $uvProblem = Get-UvProblem $uv ([IO.File]::ReadAllText((Join-Path $Repo 'server\pyproject.toml')))
    if ($uvProblem) {
        Write-Fail "uv ${uvProblem}: winget upgrade --id=astral-sh.uv -e, or uv self update"
        $missing = $true
    } else { Write-Ok $uvText }
    if (-not (Get-Command -Name 'uv.exe' -CommandType Application -ErrorAction SilentlyContinue)) {
        Write-Note "uv is not on PATH yet (found $uv). Open a new PowerShell window later so that start.ps1 finds it."
    }
} else {
    if ($winget) { Write-Fail 'uv missing: winget install --id=astral-sh.uv -e' }
    else { Write-Fail 'uv missing: see https://docs.astral.sh/uv/getting-started/installation/' }
    $missing = $true
}
$node = Find-Tool 'node.exe' @((Join-EnvPath 'ProgramFiles' 'nodejs\node.exe'))
# npm.cmd, not npm.ps1: the .ps1 wrapper is blocked under some execution policies
$npm = Find-Tool 'npm.cmd' @((Join-EnvPath 'ProgramFiles' 'nodejs\npm.cmd'))
if ($node -and $npm) {
    $nodeVersion = @(Get-ToolOutput $node @('--version'))
    $nodeMajor = 0
    if ($nodeVersion.Count -gt 0 -and $nodeVersion[0] -match '^v(\d+)\.') { $nodeMajor = [int]$Matches[1] }
    if ($nodeMajor -ge 20) {
        Write-Ok "Node.js $($nodeVersion[0])"
    } else {
        $found = 'unknown version'
        if ($nodeVersion.Count -gt 0) { $found = $nodeVersion[0] }
        if ($winget) { Write-Fail "Node.js 20 or later required (found $found): winget install --id=OpenJS.NodeJS.LTS -e" }
        else { Write-Fail "Node.js 20 or later required (found $found): https://nodejs.org" }
        $missing = $true
    }
} else {
    if ($winget) { Write-Fail 'Node.js/npm missing: winget install --id=OpenJS.NodeJS.LTS -e' }
    else { Write-Fail 'Node.js/npm missing: install the LTS version from https://nodejs.org' }
    $missing = $true
}
if ($missing) {
    if (-not $winget) {
        Write-Note 'winget (App Installer from the Microsoft Store) makes these installs one command each.'
    }
    $again = "powershell -ExecutionPolicy Bypass -File `"$Repo\setup.ps1`"$CalledWith"
    if ($StudioHome.TrimEnd('\', '/') -ne (Get-DefaultHome)) { $again = "`$env:STUDIO_HOME = '$StudioHome'; $again" }
    Stop-Setup "Please install the missing tools. Then open a new PowerShell window (so PATH is updated) and run: $again"
}

# ---------------------------------------------------------------- 3. dependencies
$serverDir = Join-Path $Repo 'server'
$webDir = Join-Path $Repo 'web'
if (-not $Verify -and -not $List) {
    Write-Step 'Installing dependencies'
    Invoke-Tool $uv @('sync', '--frozen') $serverDir
    if ($LASTEXITCODE -ne 0) { Stop-Setup 'uv sync failed (see the messages above). Running .\setup.ps1 again retries it.' }
    Write-Ok 'Python environment (server\.venv)'
    Invoke-Tool $npm @('ci', '--no-fund', '--no-audit', '--loglevel=error') $webDir
    if ($LASTEXITCODE -ne 0) { Stop-Setup 'npm ci failed (see the messages above).' }
    Write-Ok 'Interface: npm packages'
    Invoke-Tool $npm @('ci', '--prefix', 'tools/eslint', '--no-fund', '--no-audit', '--loglevel=error') $webDir
    if ($LASTEXITCODE -ne 0) { Stop-Setup 'npm ci for ESLint failed (see the messages above).' }
    Write-Ok 'ESLint (for the code checks)'
    Invoke-Tool $npm @('run', 'build', '--silent') $webDir
    if ($LASTEXITCODE -ne 0) { Stop-Setup 'Building the interface failed (see the messages above).' }
    Write-Ok 'Interface built (server\static)'
    # Everything an open update still had to do is done
    Remove-Item -LiteralPath (Join-Path $Repo '.git\studio-update') -Force -ErrorAction SilentlyContinue

    # Pointer for the desktop app: which repo, which port (keeps other keys of the file)
    $pointer = Join-Path $StudioHome 'desktop.json'
    $data = [ordered]@{}
    if (Test-Path -LiteralPath $pointer -PathType Leaf) {
        try {
            $old = [IO.File]::ReadAllText($pointer) | ConvertFrom-Json
            foreach ($p in $old.PSObject.Properties) { $data[$p.Name] = $p.Value }
        } catch {
            Write-Note "desktop.json could not be read and is written again ($($_.Exception.Message))."
        }
    }
    $port = 8790
    $envPort = Get-EnvValue 'STUDIO_PORT'
    $parsed = 0
    if ($envPort -and [int]::TryParse($envPort, [ref]$parsed) -and $parsed -gt 0) { $port = $parsed }
    elseif ($data.Contains('port') -and [int]::TryParse([string]$data['port'], [ref]$parsed) -and $parsed -gt 0) { $port = $parsed }
    $data['repo'] = $Repo
    $data['port'] = $port
    $json = $data | ConvertTo-Json -Depth 5
    [IO.File]::WriteAllText($pointer, $json, (New-Object System.Text.UTF8Encoding $false))
    Write-Ok "Desktop app pointer: $pointer"
} elseif (-not (Test-Path -LiteralPath (Join-Path $serverDir '.venv') -PathType Container)) {
    Stop-Setup 'The Python environment is missing. Run .\setup.ps1 first.'
}

# ---------------------------------------------------------------- 4. engines and models
# The catalog decides what fits this computer (server\src\studio_server\catalog.py); the same code
# downloads in the app. Files come only from the catalog hosts and are verified by sha256.
if (-not $List) {
    $probe = 'from studio_server import hardware as h, catalog as c; hw = h.detect(); ' +
             'print(h.llama_build(hw).get(''variant'') or ''-'', c.sdcpp_build(hw).get(''variant'') or ''-'')'
    $builds = @(Get-ToolOutput $uv @('run', '--no-sync', '--quiet', 'python', '-c', $probe) $serverDir)
    if ($LASTEXITCODE -eq 0 -and $builds.Count -gt 0) {
        $pair = @($builds[-1] -split ' ')
        if ($pair.Count -ge 2) {
            $sd = $pair[1]
            if ($sd -eq '-') { $sd = 'none for this processor' }
            Write-Host ''
            Write-Ok "Builds for this computer: llama.cpp $($pair[0]), stable-diffusion.cpp $sd"
        }
    }
}
$setupArgs = @('run', '--no-sync', '--quiet', 'python', '-m', 'studio_server.model_setup')
if ($List) {
    $setupArgs += '--list'
} else {
    if ($ModelSpec) { $setupArgs += @('--models', $ModelSpec) }
    if ($NoExtras) { $setupArgs += '--no-extras' }
    if ($Verify) { $setupArgs += '--verify' }
    if ($AcceptLicenses) { $setupArgs += '--accept-licenses' }
}
Invoke-Tool $uv $setupArgs $serverDir
$status = $LASTEXITCODE
if ($List) { exit $status }
if ($status -eq 2) { exit 2 }
if ($status -ne 0) { $script:Errors++ }

# ---------------------------------------------------------------- result
Write-Host ''
if ($script:Errors -gt 0) {
    Write-Host 'Problems found. ' -ForegroundColor Red -NoNewline
    Write-Host 'The messages above say what is missing; running .\setup.ps1 again resumes downloads.'
    exit 1
}
Write-Host 'Done. ' -ForegroundColor Green -NoNewline
Write-Host "Data and models are in $StudioHome"
if (-not $Verify) {
    $portText = 8790
    $envPort = Get-EnvValue 'STUDIO_PORT'
    if ($envPort) { $portText = $envPort }
    Write-Host ''
    Write-Host 'Start:'
    if ($StudioHome.TrimEnd('\', '/') -ne (Get-DefaultHome)) { Write-Host "  `$env:STUDIO_HOME = '$StudioHome'" }
    Write-Host "  powershell -ExecutionPolicy Bypass -File .\start.ps1  -> http://localhost:$portText in your browser"
    Write-Host '  or the Cloudfree Studio desktop app (installer from the GitHub release, see docs\INSTALL.md)'
    if ($ModelSpec -eq 'none') {
        Write-Host ''
        Write-Host 'No models yet: the app suggests models for this computer on first start (Models).'
    }
    if ($StudioHome.TrimEnd('\', '/') -ne (Get-DefaultHome)) {
        Write-Host ''
        Write-Host "Without STUDIO_HOME, Studio starts empty in $(Get-DefaultHome). To set it for good for your user account:"
        Write-Host "  [Environment]::SetEnvironmentVariable('STUDIO_HOME', '$StudioHome', 'User')"
    }
}
exit 0
