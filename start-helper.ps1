# Starts the apply helper on this PC. Easiest: double-click start-helper.cmd, which runs this file.
# The first run makes a Python environment here (.venv) and installs Playwright; it uses the Edge
# already on Windows, so no browser is downloaded. Change the address below if your site moves.
$JobFinderAddress = "https://sandstead.tech:3001"

Set-Location $PSScriptRoot
# Files from a downloaded zip are marked "from the internet"; unmark this folder's files.
Get-ChildItem $PSScriptRoot -File | Unblock-File

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "Python isn't installed (or isn't on PATH). Install Python 3.11 or newer from python.org," -ForegroundColor Red
    Write-Host "ticking 'Add python.exe to PATH', then start this again." -ForegroundColor Red
    exit 1
}

$HelperPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $HelperPython)) {
    Write-Host "First run: setting up (a minute or two)..."
    python -m venv .venv
}
# The helper stops with exit code 3 after updating itself from the site; it is then started again,
# after installing anything the new version needs (quick when nothing changed).
$UpdatedExitCode = 3
do {
    & $HelperPython -m pip install --disable-pip-version-check -q -r requirements.txt
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Installing what the helper needs didn't work. Check the internet connection and try again." -ForegroundColor Red
        exit 1
    }
    & $HelperPython apply_helper.py --server $JobFinderAddress
    $HelperExitCode = $LASTEXITCODE
} while ($HelperExitCode -eq $UpdatedExitCode)
exit $HelperExitCode
