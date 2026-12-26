param(
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Venv = Join-Path $Root ".venv-win"
$Python = Join-Path $Venv "Scripts\python.exe"

if (-not (Test-Path $Python)) {
    $launcher = $null
    $launcherArgs = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($tag in @("-3.12", "-3.13", "-3.11")) {
            $probe = & py $tag -c "import sys; print('OK')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $probe -match "OK") {
                $launcher = "py"
                $launcherArgs = @($tag)
                break
            }
        }
    }
    if (-not $launcher -and (Get-Command python -ErrorAction SilentlyContinue)) {
        $version = & python -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $version -match "^3\.1[1-3]$") {
            $launcher = "python"
        }
    }
    if (-not $launcher) {
        throw "Python 3.11, 3.12 or 3.13 is required. Install Python 3.12 from https://www.python.org/downloads/windows/ and enable 'Add python.exe to PATH'."
    }
    & $launcher @launcherArgs -m venv $Venv
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create the Windows virtual environment."
    }
}

if (-not $SkipInstall) {
    & $Python -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) {
        throw "Could not update pip."
    }
    Push-Location $Root
    try {
        & $Python -m pip install -e ".[dev]"
        if ($LASTEXITCODE -ne 0) {
            throw "Could not install MinerHub dependencies."
        }
    } finally {
        Pop-Location
    }
}

$Dist = Join-Path $Root "windows\dist"
$Work = Join-Path $Root "windows\build"

& $Python -m PyInstaller --noconfirm --clean --distpath $Dist --workpath $Work (Join-Path $PSScriptRoot "MinerHub.spec")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

Write-Host "Built $Dist\MinerHub\MinerHub.exe"
