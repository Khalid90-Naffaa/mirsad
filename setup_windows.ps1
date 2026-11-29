$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$pythonExe = Join-Path $projectRoot '.venv-gemini\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) {
    & py -3.13 -m venv (Join-Path $projectRoot '.venv-gemini')
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.13 environment creation failed' }
}
& $pythonExe -m pip install -r (Join-Path $projectRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
& $pythonExe -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Dependency check failed' }
& $pythonExe -B -c "from backend.app import app; from backend.classification_contract import CATEGORIES; assert len(CATEGORIES)==4; print('Gemini server imports OK; no local weights required')"
if ($LASTEXITCODE -ne 0) { throw 'Server import check failed' }
Write-Host 'Ready. Add GEMINI_API_KEY in .env, then run Start-Raased.cmd.'
