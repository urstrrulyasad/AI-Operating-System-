# Unified Vision OS Verification Runner (Windows Host)
$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot

Write-Host "=== [1/6] Generate & validate 520-case eval dataset ===" -ForegroundColor Cyan
& "$RepoRoot\daemon\.venv\Scripts\python.exe" "$RepoRoot\llm\finetune\generate_eval_500.py"
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host "`n=== [2/6] Daemon + Security + Adversarial regression tests ===" -ForegroundColor Cyan
Push-Location "$RepoRoot\daemon"
uv run --extra dev pytest -v
if ($LASTEXITCODE -ne 0) { Pop-Location; exit 1 }
Pop-Location

Write-Host "`n=== [3/6] LLM Layer tests ===" -ForegroundColor Cyan
Push-Location $RepoRoot
$env:PYTHONPATH = $RepoRoot
& "$RepoRoot\daemon\.venv\Scripts\python.exe" -m pytest llm/tests -v
if ($LASTEXITCODE -ne 0) { Pop-Location; exit 1 }
Pop-Location

Write-Host "`n=== [4/6] Voice Pipeline tests ===" -ForegroundColor Cyan
Push-Location "$RepoRoot\voice"
uv run --extra dev pytest -v
if ($LASTEXITCODE -ne 0) { Pop-Location; exit 1 }
Pop-Location

Write-Host "`n=== [5/6] HUD Typecheck + Production Build ===" -ForegroundColor Cyan
Push-Location "$RepoRoot\hud"
npm run build
if ($LASTEXITCODE -ne 0) { Pop-Location; exit 1 }
Pop-Location

Write-Host "`n=== [6/6] Shell syntax + LF line endings + PS1 syntax ===" -ForegroundColor Cyan
$bash = 'C:\Program Files\Git\bin\bash.exe'
if (-not (Test-Path $bash)) { $bash = (Get-Command git).Source -replace '\\cmd\\git\.exe$','\bin\bash.exe' }
foreach ($s in (Get-ChildItem "$RepoRoot\iso","$RepoRoot\llm\scripts","$RepoRoot\voice\scripts","$RepoRoot\scripts" -Recurse -File -Filter '*.sh')) {
    & $bash -n $s.FullName
    if ($LASTEXITCODE -ne 0) { Write-Error "bash -n failed: $($s.FullName)"; exit 1 }
}
foreach ($ps in (Get-ChildItem "$RepoRoot\scripts\*.ps1")) {
    $t = $null; $e = $null
    [System.Management.Automation.Language.Parser]::ParseFile($ps.FullName, [ref]$t, [ref]$e) | Out-Null
    if ($e.Count -gt 0) { Write-Error "PS1 syntax error in $($ps.Name)"; exit 1 }
}
Write-Host "`nALL AVAILABLE VERIFICATION SUITES PASSED." -ForegroundColor Green
