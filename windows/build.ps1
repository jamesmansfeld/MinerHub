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

$Dist = Join-Path $Root "windows"
$Work = Join-Path $Root "windows\build"

& $Python -m PyInstaller --noconfirm --clean --distpath $Dist --workpath $Work (Join-Path $PSScriptRoot "MinerHubOneFile.spec")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

$Exe = Join-Path $Dist "MinerHub.exe"

if ($env:MINERHUB_SIGN_CERT) {
    $signTool = $null
    $command = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($command) {
        $signTool = $command.Source
    } else {
        $kits = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
        if (Test-Path $kits) {
            $found = Get-ChildItem $kits -Recurse -Filter signtool.exe -ErrorAction SilentlyContinue |
                Where-Object { $_.FullName -match "\\x64\\signtool\.exe$" } |
                Sort-Object FullName -Descending |
                Select-Object -First 1
            if ($found) {
                $signTool = $found.FullName
            }
        }
    }
    if (-not $signTool) {
        throw "MINERHUB_SIGN_CERT is set but signtool.exe was not found. Install the Windows SDK or unset MINERHUB_SIGN_CERT."
    }
    $signArgs = @("sign", "/fd", "SHA256", "/tr", "http://timestamp.digicert.com", "/td", "SHA256")
    if (Test-Path $env:MINERHUB_SIGN_CERT) {
        $signArgs += @("/f", $env:MINERHUB_SIGN_CERT)
    } elseif ($env:MINERHUB_SIGN_CERT -match "^[0-9A-Fa-f]{40}$") {
        $signArgs += @("/sha1", $env:MINERHUB_SIGN_CERT)
    } else {
        throw "MINERHUB_SIGN_CERT must be a PFX file path or a 40-character certificate thumbprint."
    }
    if ($env:MINERHUB_SIGN_PASSWORD) {
        $signArgs += @("/p", $env:MINERHUB_SIGN_PASSWORD)
    }
    & $signTool @signArgs $Exe
    if ($LASTEXITCODE -ne 0) {
        throw "signtool signing failed."
    }
    Write-Host "Signed $Exe"
} else {
    Write-Warning "MinerHub.exe is unsigned. Windows Defender SmartScreen or antivirus heuristics may flag unsigned PyInstaller builds; set MINERHUB_SIGN_CERT (PFX path or SHA1 thumbprint) and optionally MINERHUB_SIGN_PASSWORD to sign it."
}

Write-Host "Built $Exe"
