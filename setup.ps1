#Requires -Version 5.1
<#
.SYNOPSIS
Set up Cloudfree Studio on Windows: check the system and the tools, install the dependencies,
then download the engines and models for this computer from the model catalog and verify them
by sha256. Safe to run again: anything present is skipped, interrupted downloads resume.

.DESCRIPTION
  .\setup.ps1                        recommended models for this computer
  .\setup.ps1 -Models minimal        only the smallest chat model that runs here
  .\setup.ps1 -Models none           runtime only; choose the models later in the app (Models)
  .\setup.ps1 -Models ID,ID          exactly these catalog entries (see -List), plus their engines
  .\setup.ps1 -Models all            everything in the catalog that runs here
  .\setup.ps1 -NoExtras              without knowledge and upscaling
  .\setup.ps1 -AcceptLicenses        licenses that need consent (Qwen Image) count as read and accepted
  .\setup.ps1 -List                  show the catalog for this computer (* = recommended)
  .\setup.ps1 -Verify                download nothing, verify what is installed (sha256 of every file)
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

  .\setup.ps1                        recommended models for this computer
  .\setup.ps1 -Models minimal        only the smallest chat model that runs here
  .\setup.ps1 -Models none           runtime only; choose the models later in the app (Models)
  .\setup.ps1 -Models ID,ID          exactly these catalog entries (see -List), plus their engines
  .\setup.ps1 -Models all            everything in the catalog that runs here
  .\setup.ps1 -NoExtras              without knowledge and upscaling
  .\setup.ps1 -AcceptLicenses        licenses that need consent (Qwen Image) count as read and accepted
  .\setup.ps1 -List                  show the catalog for this computer (* = recommended)
  .\setup.ps1 -Verify                download nothing, verify what is installed (sha256 of every file)
  .\setup.ps1 -Help                  this help

If PowerShell refuses to run scripts:  powershell -ExecutionPolicy Bypass -File .\setup.ps1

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
for ($i = 0; $i -lt $Rest.Count; $i++) {
    $arg = $Rest[$i]
    switch -Regex ($arg) {
        '^--models=(.+)$' { $ModelSpec = $Matches[1]; continue }
        '^--models$' {
            if ($i + 1 -ge $Rest.Count) { Write-Host '--models needs a value (see .\setup.ps1 -Help)'; exit 2 }
            $i++
            $ModelSpec = $Rest[$i]
            continue
        }
        '^--(no-extras|ohne-extras)$' { $NoExtras = [switch]$true; continue }
        '^--(verify|pruefen)$' { $Verify = [switch]$true; continue }
        '^--accept-licenses$' { $AcceptLicenses = [switch]$true; continue }
        '^--list$' { $List = [switch]$true; continue }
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

function Get-StudioHome {
    # The same rule as platform_support.default_home(), setup.sh and the desktop app.
    $explicit = Get-EnvValue 'STUDIO_HOME'
    if ($explicit) {
        if ($explicit.StartsWith('~')) { $explicit = $HOME + $explicit.Substring(1) }
        return $explicit
    }
    $base = Get-EnvValue 'LOCALAPPDATA'
    if (-not $base) { $base = Join-Path $HOME 'AppData\Local' }
    return (Join-Path $base 'CloudfreeStudio')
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
    Write-Note 'Windows on arm64: chat and knowledge run on the processor (llama.cpp). Images need an x64 PC in this version.'
}
Write-Note 'Dictation needs a Mac with Apple silicon in this version; everything else works on Windows (see docs\HARDWARE.md).'

$ramGB = 0
try {
    $cs = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop
    $ramGB = [int][math]::Floor([double]$cs.TotalPhysicalMemory / 1GB)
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
    Write-Ok $uvText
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
    Stop-Setup 'Please install the missing tools, open a new PowerShell window (so PATH is updated) and run .\setup.ps1 again.'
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
    Write-Host "  .\start.ps1                    -> http://localhost:$portText in your browser"
    Write-Host '  or the Cloudfree Studio desktop app (installer from the GitHub release, see docs\INSTALL.md)'
    if ($ModelSpec -eq 'none') {
        Write-Host ''
        Write-Host 'No models yet: the app suggests models for this computer on first start (Models).'
    }
    if (Get-EnvValue 'STUDIO_HOME') {
        Write-Host ''
        Write-Host 'Important: STUDIO_HOME must be set when starting too. To keep it for your user account:'
        Write-Host "  [Environment]::SetEnvironmentVariable('STUDIO_HOME', '$StudioHome', 'User')"
    }
}
exit 0
