#Requires -Version 5.1
# Ask the running Cloudfree Studio something from the terminal:
#   .\studio.ps1 "What is a haiku?"
#   Get-Content notes.txt | .\studio.ps1 "Summarize this"
# Needs the local API (Settings > Local API). All options: .\studio.ps1 --help
# If PowerShell refuses to run scripts: powershell -ExecutionPolicy Bypass -File .\studio.ps1 "..."
# This file is ASCII only on purpose: Windows PowerShell 5.1 misreads UTF-8 files without a BOM.
$ErrorActionPreference = 'Continue'
$python = Join-Path $PSScriptRoot 'server\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    [Console]::Error.WriteLine('Studio is not set up here yet. Run .\setup.ps1 first.')
    exit 2
}
# Text goes to and from the program as UTF-8, also in Windows PowerShell 5.1
$utf8 = New-Object System.Text.UTF8Encoding $false
$OutputEncoding = $utf8
try { [Console]::OutputEncoding = $utf8 } catch { }
$env:STUDIO_ASK_NAME = '.\studio.ps1'
# Windows PowerShell takes a text apart that has a double quote in it or a backslash at its end, and a part of
# the question could become an option. Such words go to the program in its environment instead.
$words = $args
if (@($args | Where-Object { "$_" -match '"|\\$' }).Count -gt 0) {
    $between = [string][char]31
    $env:STUDIO_ASK_ARGS = @($args | ForEach-Object { "$_".Replace($between, '') }) -join $between
    $words = @()
}
try {
    if ($MyInvocation.ExpectingInput) {
        $input | & $python -IB -m studio_server.ask @words
    } else {
        & $python -IB -m studio_server.ask @words
    }
} finally {
    Remove-Item Env:STUDIO_ASK_ARGS -ErrorAction SilentlyContinue
}
exit $LASTEXITCODE
