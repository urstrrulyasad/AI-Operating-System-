# Builds the full bootable Vision OS hybrid BIOS+UEFI ISO inside Docker (Debian 13 Trixie).
param(
    [ValidateSet('qwen2.5-1.5b', 'qwen3-0.6b')]
    [string]$Preset = 'qwen2.5-1.5b',

    [ValidateSet('trixie', 'backports', 'deb')]
    [string]$KernelSource = 'trixie',

    [ValidateSet('avx2', 'sse42')]
    [string]$CpuArch = 'avx2',

    [switch]$Clean
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot

# Ensure Docker daemon is running
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker Desktop is not running. Start Docker Desktop and re-run .\scripts\build-iso.ps1"
    exit 1
}

if ($Clean -and (Test-Path "$RepoRoot\.cache\live-build")) {
    Write-Host "[build-iso] Clearing cached live-build directory..." -ForegroundColor Yellow
    Remove-Item -Recurse -Force "$RepoRoot\.cache\live-build"
}

Write-Host "[build-iso] Ensuring HUD production bundle is built..." -ForegroundColor Cyan
Push-Location "$RepoRoot\hud"
npm run build
Pop-Location

Write-Host "[build-iso] Building Docker builder image (vision-iso-builder:trixie)..." -ForegroundColor Cyan
docker build -t vision-iso-builder:trixie -f "$RepoRoot\iso\Dockerfile" "$RepoRoot\iso"

Write-Host "[build-iso] Running full ISO build (preset=$Preset, kernel=$KernelSource, cpu=$CpuArch)..." -ForegroundColor Green
$VolArgs = @('-v', 'vision-rootfs-cache:/cache')
if ($Clean) {
    docker run --rm -v vision-rootfs-cache:/cache vision-iso-builder:trixie -c 'rm -rf /cache/live-build'
}
docker run --rm --privileged `
    -v "${RepoRoot}:/work" `
    @VolArgs `
    -e "VISION_CACHE_DIR=/cache" `
    -e "VISION_LLM_PRESET=$Preset" `
    -e "VISION_KERNEL_SOURCE=$KernelSource" `
    -e "VISION_CPU_ARCH=$CpuArch" `
    vision-iso-builder:trixie `
    /work/iso/build-iso.sh

Write-Host "[build-iso] Output ISO: $RepoRoot\dist\vision-os-amd64.iso" -ForegroundColor Green
