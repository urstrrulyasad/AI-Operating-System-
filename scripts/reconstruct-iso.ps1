# Reconstructs split Vision OS ISO parts with strict per-part & full-ISO SHA-256 verification.
# Never silently overwrites an existing ISO.
param(
    [string]$PartsDir = '.',
    [string]$OutputIso = ''
)

$ErrorActionPreference = 'Stop'
$ManifestPath = Join-Path $PartsDir 'ISO_PARTS_MANIFEST.txt'
$SumsPath = Join-Path $PartsDir 'PART_SHA256SUMS'

if (-not (Test-Path $ManifestPath) -or -not (Test-Path $SumsPath)) {
    Write-Error "Missing ISO_PARTS_MANIFEST.txt or PART_SHA256SUMS in $PartsDir"
    exit 1
}

$Lines = Get-Content $ManifestPath
$IsoName = ($Lines | Where-Object { $_ -like '# FULL_ISO_NAME=*' } | Select-Object -First 1) -replace '^# FULL_ISO_NAME=', ''
$ExpectedFull = (($Lines | Where-Object { $_ -like '# FULL_ISO_SHA256=*' } | Select-Object -First 1) -replace '^# FULL_ISO_SHA256=', '').ToLower()
$Parts = $Lines | Where-Object { $_ -and -not $_.StartsWith('#') }

if (-not $OutputIso) {
    $OutputIso = Join-Path (Get-Location) $IsoName
}
if (Test-Path $OutputIso) {
    Write-Error "Output file already exists (refusing to overwrite): $OutputIso"
    exit 1
}

Write-Host "[reconstruct] Verifying individual part checksums..." -ForegroundColor Cyan
$ExpectedMap = @{}
foreach ($row in (Get-Content $SumsPath)) {
    if ($row -match '^([0-9a-fA-F]{64})\s+(.+)$') {
        $ExpectedMap[$Matches[2].Trim()] = $Matches[1].ToLower()
    }
}

foreach ($part in $Parts) {
    $pPath = Join-Path $PartsDir $part
    if (-not (Test-Path $pPath)) {
        Write-Error "Missing ISO part: $pPath"
        exit 1
    }
    $actual = (Get-FileHash -Algorithm SHA256 $pPath).Hash.ToLower()
    if ($actual -ne $ExpectedMap[$part]) {
        Write-Error "SHA-256 mismatch for ${part}: expected=$($ExpectedMap[$part]) actual=$actual"
        exit 1
    }
    Write-Host "  [OK] $part" -ForegroundColor Green
}

$TmpOut = "$OutputIso.assembling"
Write-Host "[reconstruct] Combining $($Parts.Count) parts -> $OutputIso ..." -ForegroundColor Cyan
$outStream = [System.IO.File]::Create($TmpOut)
try {
    foreach ($part in $Parts) {
        $inStream = [System.IO.File]::OpenRead((Join-Path $PartsDir $part))
        try { $inStream.CopyTo($outStream) } finally { $inStream.Dispose() }
    }
} finally {
    $outStream.Dispose()
}

$FullActual = (Get-FileHash -Algorithm SHA256 $TmpOut).Hash.ToLower()
if ($FullActual -ne $ExpectedFull) {
    Remove-Item -Force $TmpOut
    Write-Error "Final ISO SHA-256 mismatch! expected=$ExpectedFull actual=$FullActual"
    exit 1
}

Move-Item $TmpOut $OutputIso
Write-Host "[reconstruct] SUCCESS -> $OutputIso (sha256=$FullActual)" -ForegroundColor Green
