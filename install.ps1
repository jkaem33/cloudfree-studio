# Cloudfree Studio - one-line install for Windows 10/11 (x64 and arm64), Windows PowerShell 5.1 or PowerShell 7:
#
#   irm https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.ps1 | iex
#
# With setup options (they are passed on to setup.ps1):
#
#   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.ps1))) -Models minimal
#
# What it does, and nothing else:
#   1. checks Windows (64-bit) and that Node.js 20+ is there. If not, it says how to install it and changes nothing;
#   2. installs uv (https://docs.astral.sh/uv/) for this user if it is missing - no admin rights;
#   3. gets the latest release of Cloudfree Studio into STUDIO_HOME\website
#      (git clone if git is there, else the release archive from GitHub);
#   4. runs setup.ps1 with every argument you give it. Without -Models it installs only the runtime:
#      the app's welcome screen then recommends models for this computer and downloads them when you click.
#
# STUDIO_HOME picks the data folder (default %LOCALAPPDATA%\CloudfreeStudio). CLOUDFREE_REF picks a tag or
# branch instead of the latest release (CLOUDFREE_REPO_URL another git source, for CI). Run it again to update an install that came from git.
# Inside a git install, .\setup.ps1 -Update does the same update without this installer (see docs/INSTALL.md).
# ASCII only on purpose: Windows PowerShell 5.1 reads scripts without a BOM as the system code page.

$ErrorActionPreference = 'Stop'
$RepoSlug = 'jkaem33/cloudfree-studio'
$SetupArgs = @($args)
# Exactly vX.Y.Z, the same rule as setup.ps1 -Update and the app's update check.
$ReleaseTagPattern = '^v[0-9]+\.[0-9]+\.[0-9]+\z'

function Invoke-Git([string[]]$GitArgs, [switch]$Capture) {
    # Windows PowerShell 5.1 turns every stderr line of a native program into a terminating error while
    # $ErrorActionPreference is 'Stop' (git writes warnings and progress there): judge by the exit code only.
    $saved = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & git @GitArgs 2>&1 | ForEach-Object { "$_" }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $saved
    }
    if ($Capture) { return @{ Code = $code; Output = @($out) } }
    foreach ($line in $out) { if ($line) { Write-Host $line } }
    return $code
}

function Stop-Install([string]$Message) {
    Write-Host "error: $Message" -ForegroundColor Red
    throw $Message
}

if (-not [Environment]::Is64BitOperatingSystem) {
    Stop-Install 'Cloudfree Studio needs 64-bit Windows. See docs/HARDWARE.md.'
}
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is very slow with the progress bar in 5.1

$StudioHome = $env:STUDIO_HOME
if (-not $StudioHome) { $StudioHome = Join-Path $env:LOCALAPPDATA 'CloudfreeStudio' }
$Target = Join-Path $StudioHome 'website'

# 1. what this installer does not bring: said before anything is loaded
$node = Get-Command node.exe, (Join-Path $env:ProgramFiles 'nodejs\node.exe') -ErrorAction SilentlyContinue | Select-Object -First 1
$nodeMajor = 0
if ($node) { try { if ("$(& $node.Path --version)" -match '^v(\d+)\.') { $nodeMajor = [int]$Matches[1] } } catch { } }
if ($nodeMajor -lt 20) {
    Stop-Install ('Node.js 20 or later is missing. Nothing was changed yet. Install it with: winget install --id=OpenJS.NodeJS.LTS -e ' +
        '(or the LTS version from https://nodejs.org). Then open a new PowerShell window and run the same line again.')
}

# 2. uv
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host 'Installing uv (manages Cloudfree Studio''s Python) for this user ...'
    $env:UV_NO_MODIFY_PATH = '1'
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    Remove-Item Env:UV_NO_MODIFY_PATH -ErrorAction SilentlyContinue
    $env:Path = (Join-Path $HOME '.local\bin') + ';' + $env:Path
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Stop-Install 'uv was installed but is not on PATH; open a new PowerShell window and run this again.'
    }
}

# 3. which release
$Ref = $env:CLOUDFREE_REF
if (-not $Ref) {
    try {
        $Ref = (Invoke-RestMethod "https://api.github.com/repos/$RepoSlug/releases/latest" -Headers @{ 'User-Agent' = 'cloudfree-install' }).tag_name
    } catch { $Ref = $null }
    if (-not $Ref) { Stop-Install 'Could not find the latest release on GitHub (offline?). Set $env:CLOUDFREE_REF = ''main'' to use the main branch.' }
    if ($Ref -notmatch $ReleaseTagPattern) { Stop-Install "GitHub answered with an unexpected release tag: $Ref" }
}
Write-Host "Cloudfree Studio $Ref -> $Target"

# 4. get it. A release is always named as refs/tags/..., because a branch may have the same name.
$IsRelease = $Ref -match $ReleaseTagPattern
$Source = $Ref
if ($IsRelease) { $Source = "refs/tags/$Ref" }
New-Item -ItemType Directory -Force -Path $StudioHome | Out-Null
$git = Get-Command git -ErrorAction SilentlyContinue
if ((Test-Path (Join-Path $Target '.git')) -and $git) {
    $st = Invoke-Git @('-C', $Target, 'status', '--porcelain') -Capture
    if ($st.Code -ne 0) { Stop-Install "git status failed in $Target." }
    if (($st.Output -join '').Trim()) { Stop-Install "$Target has local changes; commit or stash them first." }
    if ((Invoke-Git @('-C', $Target, 'fetch', '--quiet', '--tags', 'origin')) -ne 0) { Stop-Install 'git fetch failed.' }
    if ((Invoke-Git @('-C', $Target, 'checkout', '--quiet', $Source)) -ne 0) { Stop-Install "git checkout $Ref failed." }
    if (-not $Ref.StartsWith('v')) {
        if ((Invoke-Git @('-C', $Target, 'pull', '--quiet', '--ff-only', 'origin', $Ref)) -ne 0) { Stop-Install 'git pull failed.' }
    }
} elseif (Test-Path $Target) {
    if (-not (Test-Path (Join-Path $Target 'setup.ps1'))) { Stop-Install "$Target exists and is not Cloudfree Studio; move it away or set STUDIO_HOME." }
    Write-Host "Keeping the existing copy in $Target (not a git checkout; it is not updated)."
} elseif ($git) {
    $url = $env:CLOUDFREE_REPO_URL
    if (-not $url) { $url = "https://github.com/$RepoSlug.git" }
    if ($IsRelease) {
        if ((Invoke-Git @('clone', '--quiet', '--depth', '1', '--no-checkout', $url, $Target)) -ne 0) { Stop-Install 'git clone failed.' }
        $code = Invoke-Git @('-C', $Target, 'fetch', '--quiet', '--depth', '1', 'origin', "${Source}:$Source")
        if ($code -eq 0) { $code = Invoke-Git @('-C', $Target, '-c', 'advice.detachedHead=false', 'checkout', '--quiet', $Source) }
        if ($code -ne 0) {
            Remove-Item -Recurse -Force $Target   # just cloned and still without files: the next run starts again
            Stop-Install "Could not get release $Ref."
        }
    } elseif ((Invoke-Git @('clone', '--quiet', '--depth', '1', '--branch', $Ref, $url, $Target)) -ne 0) {
        Stop-Install 'git clone failed.'
    }
} else {
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('cloudfree-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    try {
        $zip = Join-Path $tmp 'src.zip'
        Invoke-WebRequest "https://github.com/$RepoSlug/archive/$Source.zip" -OutFile $zip -UseBasicParsing
        Expand-Archive -Path $zip -DestinationPath (Join-Path $tmp 'src')
        $inner = Get-ChildItem (Join-Path $tmp 'src') -Directory | Select-Object -First 1
        Move-Item $inner.FullName $Target
    } finally {
        Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    }
}

# 5. setup
$env:STUDIO_HOME = $StudioHome
$hasModels = $false
foreach ($a in $SetupArgs) { if ("$a" -match '^-{1,2}(Models|models|Verify|verify|List|list|Help|help)') { $hasModels = $true } }
if (-not $hasModels) { $SetupArgs = @('-Models', 'none') + $SetupArgs }
$setup = Join-Path $Target 'setup.ps1'
$ErrorActionPreference = 'Continue'   # setup.ps1 is a native child here: judge it by its exit code
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $setup @SetupArgs
$setupCode = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
if ($setupCode -ne 0) { Stop-Install "setup.ps1 ended with exit code $setupCode." }
Write-Host ''
if ($StudioHome.TrimEnd('\', '/') -ne (Join-Path $env:LOCALAPPDATA 'CloudfreeStudio')) {
    Write-Host "Your own folder:         `$env:STUDIO_HOME = '$StudioHome'   (before every start; without it, a second, empty Studio starts)"
}
Write-Host "Start Cloudfree Studio:  powershell -ExecutionPolicy Bypass -File `"$(Join-Path $Target 'start.ps1')`""
Write-Host '                         (then open http://localhost:8790), or install the desktop app from the GitHub release.'
if (Test-Path (Join-Path $Target '.git')) {
    Write-Host "Update later:            powershell -ExecutionPolicy Bypass -File `"$setup`" -Update   (or Settings > About & updates in the app)"
}
