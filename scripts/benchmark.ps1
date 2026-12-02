param(
    [Parameter(Mandatory=$true)][string]$Source,
    [ValidateRange(1,5000)][int]$Limit = 1000,
    [ValidateRange(1,5000)][int]$ProcessingLimit = 100,
    [ValidateRange(1,500)][int]$OcrLimit = 100
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
$desktopPython = Join-Path (Split-Path $repoRoot -Parent) 'race-photo-preprocessor/.venv-dev/Scripts/python.exe'
if (!(Test-Path -LiteralPath $desktopPython)) { throw 'Set up the sibling desktop environment first.' }
if (!(Test-Path -LiteralPath $Source)) { throw 'Source folder does not exist.' }
Push-Location $repoRoot
try {
    # All experiments are sequential. Upload fixtures are generated synthetic data,
    # independent from the read-only real-photo preprocessing source.
    & $desktopPython scripts/validate-local.py
    if ($LASTEXITCODE -ne 0) { throw 'Local stack definition failed isolation checks.' }
    & $desktopPython scripts/benchmark-workflow.py inventory
    if ($LASTEXITCODE -ne 0) { throw 'Initial inventory failed.' }
    foreach ($workers in @(1, 0)) {
        $benchArgs = @('scripts/benchmark-workflow.py', 'processing', '--source', $Source,
            '--limit', ([Math]::Min($Limit, $ProcessingLimit)), '--workers', $workers, '--repeats', 3)
        if ($workers -eq 0) { $benchArgs += @('--ocr', '--ocr-limit', $OcrLimit) }
        & $desktopPython @benchArgs
        if ($LASTEXITCODE -ne 0) { throw 'Processing benchmark failed.' }
    }
    foreach ($workers in @(1, 4)) {
        & $desktopPython scripts/benchmark-workflow.py upload --limit $Limit --workers $workers --repeats 3
        if ($LASTEXITCODE -ne 0) { throw 'Synthetic upload benchmark failed.' }
    }
    & $desktopPython scripts/benchmark-workflow.py recovery --limit 100 --repeats 1
    if ($LASTEXITCODE -ne 0) { throw 'Synthetic recovery matrix failed.' }
    Write-Output 'Cooling down before the independent paired smoke (excluded from benchmark timings).'
    Start-Sleep -Seconds 31
    Start-Sleep -Seconds 30
    & $desktopPython scripts/local-smoke.py
    if ($LASTEXITCODE -ne 0) { throw 'Paired uploader/delivery smoke failed.' }
    & $desktopPython scripts/benchmark-workflow.py inventory
    if ($LASTEXITCODE -ne 0) { throw 'Final inventory failed.' }
} finally { Pop-Location }
