# Run directly from a cloned/downloaded repository without installing globally.
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\scripts\run.ps1 scan
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = $root + [IO.Path]::PathSeparator + $env:PYTHONPATH
& python -m crypto_radar @args
exit $LASTEXITCODE
