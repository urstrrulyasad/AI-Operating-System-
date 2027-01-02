# Rebuild a Vision OS ISO without running release files or overwriting existing data.
param(
    [string]$PartsDir = '.',
    [string]$OutputIso = ''
)

$ErrorActionPreference = 'Stop'
$PartsDir = (Get-Item -LiteralPath $PartsDir).FullName
$ManifestPath = Join-Path $PartsDir 'ISO_PARTS_MANIFEST.txt'
$SumsPath = Join-Path $PartsDir 'PART_SHA256SUMS'

function Assert-RegularFile([string]$Path) {
    $Item = Get-Item -LiteralPath $Path -Force
    if ($Item.PSIsContainer -or ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $Item.Length -eq 0) {
        throw "Missing or invalid file: $Path"
    }
}

foreach ($File in @($ManifestPath, $SumsPath)) {
    Assert-RegularFile $File
    if ((Get-Item -LiteralPath $File).Length -gt 262144) { throw 'Oversized release metadata' }
}
$Lines = @(Get-Content -LiteralPath $ManifestPath)
$Sums = @(Get-Content -LiteralPath $SumsPath)
if ($Sums.Count -lt 1 -or $Sums.Count -gt 999 -or $Lines.Count -ne ($Sums.Count + 2)) {
    throw 'Incomplete release part list'
}
if ($Lines[0] -cnotmatch '^# FULL_ISO_NAME=([a-zA-Z0-9][a-zA-Z0-9._-]*\.iso)$') {
    throw 'Invalid ISO name'
}
$IsoName = $Matches[1]
if ($Lines[1] -cnotmatch '^# FULL_ISO_SHA256=([a-f0-9]{64})$') {
    throw 'Invalid ISO checksum'
}
$ExpectedFull = $Matches[1]

if (-not $OutputIso) { $OutputIso = $IsoName }
$OutputIso = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputIso)
if (Test-Path -LiteralPath $OutputIso) {
    throw "Output already exists (refusing to overwrite): $OutputIso"
}

$Parts = @()
for ($i = 0; $i -lt $Sums.Count; $i++) {
    $Part = '{0}.part-{1:D3}' -f $IsoName, ($i + 1)
    if ($Lines[$i + 2] -cne $Part -or $Sums[$i] -cnotmatch '^([a-f0-9]{64})  (.+)$') {
        throw "Invalid part list at $Part"
    }
    if ($Matches[2] -cne $Part) { throw "Mismatched checksum row for $Part" }
    $Expected = $Matches[1]
    $Path = Join-Path $PartsDir $Part
    Assert-RegularFile $Path
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash -ne $Expected) {
        throw "Checksum mismatch: $Part"
    }
    Write-Host "[reconstruct] Verified $Part"
    $Parts += $Path
}

$TmpOut = "$OutputIso.assembling.$([Guid]::NewGuid().ToString('N'))"
$OutStream = [IO.File]::Open($TmpOut, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
try {
    try {
        foreach ($PartPath in $Parts) {
            $InStream = [IO.File]::OpenRead($PartPath)
            try { $InStream.CopyTo($OutStream) } finally { $InStream.Dispose() }
        }
    } finally { $OutStream.Dispose() }
    $Actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $TmpOut).Hash.ToLowerInvariant()
    if ($Actual -cne $ExpectedFull) { throw 'Final ISO SHA-256 mismatch' }
    [IO.File]::Move($TmpOut, $OutputIso)
} finally {
    if (Test-Path -LiteralPath $TmpOut) { Remove-Item -LiteralPath $TmpOut -Force }
}
Write-Host "[reconstruct] SUCCESS -> $OutputIso (sha256=$Actual)" -ForegroundColor Green
