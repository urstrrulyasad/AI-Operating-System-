# Boot-tests dist\vision-os-amd64.iso in QEMU capped at 8 GB RAM, CPU-only.
param(
    [int]$RamMB = 8192,
    [int]$Cpus = 4,
    [switch]$Headless
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$IsoPath = "$RepoRoot\dist\vision-os-amd64.iso"

if (-not (Test-Path $IsoPath)) {
    Write-Error "ISO not found at $IsoPath. Run .\scripts\build-iso.ps1 first."
    exit 1
}

$Qemu = Get-Command qemu-system-x86_64 -ErrorAction SilentlyContinue
if (-not $Qemu) {
    Write-Error "QEMU is not installed. Install with: winget install SoftwareFreedomConservancy.QEMU"
    exit 1
}

$ArgsList = @(
    '-m', "$RamMB",
    '-smp', "$Cpus",
    '-cpu', 'max',
    '-cdrom', $IsoPath,
    '-boot', 'd',
    '-net', 'nic',
    '-net', 'user'
)

if ($Headless) {
    $ArgsList += @('-nographic', '-serial', 'mon:stdio')
} else {
    $ArgsList += @('-vga', 'virtio', '-display', 'sdl')
}

Write-Host "[run-qemu] Booting Vision OS ($RamMB MB RAM, $Cpus vCPUs, CPU-only)..." -ForegroundColor Green
& $Qemu.Source @ArgsList
