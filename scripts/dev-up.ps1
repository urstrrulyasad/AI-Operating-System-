# Runs Vision OS daemon + compiled HUD locally on Windows for fast development.
param(
    [switch]$RebuildHud
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot

if ($RebuildHud -or -not (Test-Path "$RepoRoot\hud\dist\index.html")) {
    Write-Host "[dev-up] Building Vision HUD..." -ForegroundColor Cyan
    Push-Location "$RepoRoot\hud"
    npm run build
    Pop-Location
}

$env:VISION_INTEGRITY_ENFORCE = "0"
$env:VISION_DATA_DIR = "$RepoRoot\.cache\dev-data"
$env:VISION_CONFIG_PATH = "$RepoRoot\iso\model-pack\model.toml"
$env:VISION_POLICY_PATH = "$RepoRoot\config\policy.toml"

Write-Host "[dev-up] Starting vision-daemon on http://127.0.0.1:8765 ..." -ForegroundColor Green
Write-Host "[dev-up] (Note: sealed integrity check relaxed in local dev mode only.)" -ForegroundColor DarkGray
Push-Location "$RepoRoot\daemon"
uv run vision-daemon
Pop-Location
