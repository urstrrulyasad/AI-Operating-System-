# FAST REPACK: swaps iso/model-pack/vision-llm.gguf into the cached rootfs,
# regenerates manifest.sha256, re-locks /usr/share/vision (0444), and outputs
# a fresh bootable hybrid ISO in ~2-4 minutes.
param(
    [switch]$Eval,
    [string]$EvalEndpoint = ''
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$ModelFile = "$RepoRoot\iso\model-pack\vision-llm.gguf"

if (-not (Test-Path $ModelFile)) {
    Write-Error "Missing replacement model: $ModelFile"
    exit 1
}

Write-Host "[repack-iso] Validating GGUF header and 8 GB RAM ceiling..." -ForegroundColor Cyan
Push-Location "$RepoRoot\daemon"
uv run python "$RepoRoot\llm\finetune\eval_model.py" --check-gguf $ModelFile
if ($LASTEXITCODE -ne 0) { Pop-Location; exit 1 }

if ($Eval -and $EvalEndpoint) {
    Write-Host "[repack-iso] Running tool-calling accuracy benchmark against $EvalEndpoint..." -ForegroundColor Cyan
    uv run python "$RepoRoot\llm\finetune\eval_model.py" --endpoint $EvalEndpoint
    if ($LASTEXITCODE -ne 0) { Pop-Location; exit 1 }
}
Pop-Location

docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker Desktop is not running. Start Docker Desktop and re-run .\scripts\repack-iso.ps1"
    exit 1
}

Write-Host "[repack-iso] Repacking sealed model pack into ISO via Docker..." -ForegroundColor Green
docker run --rm --privileged `
    -v "${RepoRoot}:/work" `
    -v vision-rootfs-cache:/cache `
    -e "VISION_CACHE_DIR=/cache" `
    vision-iso-builder:trixie `
    /work/iso/repack-model.sh

Write-Host "[repack-iso] DONE -> $RepoRoot\dist\vision-os-amd64.iso" -ForegroundColor Green
