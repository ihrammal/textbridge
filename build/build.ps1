<#
.SYNOPSIS
    Builds the TextBridge Windows application and, when Inno Setup is installed, the installer.

.DESCRIPTION
    Runs PyInstaller in one-folder mode, then assembles the complete relocatable layout that the
    Inno Setup script installs:

        payload\TextBridge.exe, payload\_internal\...
        payload\help, payload\sounds, payload\pdf, payload\image, payload\paddle

    Nothing is published, signed or uploaded. The installer is written to artifacts\build but is
    not run. Private licence keys are never read or copied.

.PARAMETER Version
    Display and installer version, for example 2.0.0 or 2.0.1.

.PARAMETER Python
    Python interpreter with the application requirements and PyInstaller. Defaults to the
    repository virtual environment.

.PARAMETER SkipInstaller
    Only build and stage the application; do not look for Inno Setup.

.PARAMETER NoPaddle
    Leave the Paddle runtime out of the payload. The installer will then only be useful as a
    layout check; recognition will not work in the result.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File build\build.ps1 -SkipInstaller

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File build\build.ps1 -Version 2.0.0
#>
[CmdletBinding()]
param(
    [string]$Version = "2.0.0",
    [string]$Python = "",
    [switch]$SkipInstaller,
    [switch]$NoPaddle
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BuildRoot = Join-Path $Root "artifacts\build"
$DistRoot = Join-Path $BuildRoot "dist"
$WorkRoot = Join-Path $BuildRoot "work"
$Payload = Join-Path $BuildRoot "payload"
$Spec = Join-Path $PSScriptRoot "TextBridge.spec"
$CliSpec = Join-Path $PSScriptRoot "TextBridgeCLI.spec"

if (-not $Python) {
    $Python = Join-Path $Root "python\.venv\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python was not found at '$Python'. Pass -Python with the interpreter that has the application requirements."
}

& $Python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller is not installed. Run: `"$Python`" -m pip install pyinstaller"
}

function Remove-BuildFolder([string]$Path) {
    if (Test-Path -LiteralPath $Path) {
        Remove-Item -LiteralPath $Path -Recurse -Force
    }
}

function Copy-Folder([string]$From, [string]$To) {
    if (-not (Test-Path -LiteralPath $From)) {
        throw "Required build input is missing: $From"
    }
    New-Item -ItemType Directory -Force -Path $To | Out-Null
    Copy-Item -Path (Join-Path $From "*") -Destination $To -Recurse -Force
}

Write-Host "TextBridge build $Version"
Write-Host "Repository: $Root"
Write-Host "Python:     $Python"

Remove-BuildFolder $BuildRoot
New-Item -ItemType Directory -Force -Path $BuildRoot, $DistRoot, $WorkRoot, $Payload | Out-Null

Write-Host "Running PyInstaller..."
& $Python -m PyInstaller $Spec --noconfirm --clean --distpath $DistRoot --workpath $WorkRoot
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE."
}

$AppFolder = Join-Path $DistRoot "TextBridge"
if (-not (Test-Path -LiteralPath (Join-Path $AppFolder "TextBridge.exe"))) {
    throw "PyInstaller did not produce TextBridge.exe."
}

Write-Host "Building the command-line program..."
& $Python -m PyInstaller $CliSpec --noconfirm --clean --distpath $DistRoot --workpath $WorkRoot
if ($LASTEXITCODE -ne 0) {
    throw "The command-line PyInstaller build failed with exit code $LASTEXITCODE."
}
$CliExe = Join-Path $DistRoot "textbridge-cli.exe"
if (-not (Test-Path -LiteralPath $CliExe)) {
    throw "PyInstaller did not produce textbridge-cli.exe."
}

Write-Host "Assembling the installable layout..."
Copy-Item -Path (Join-Path $AppFolder "*") -Destination $Payload -Recurse -Force
Copy-Item -LiteralPath $CliExe -Destination $Payload -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "textbridge.cmd") -Destination $Payload -Force
Copy-Folder (Join-Path $Root "help") (Join-Path $Payload "help")
Copy-Folder (Join-Path $Root "resources\sounds") (Join-Path $Payload "sounds")
Copy-Folder (Join-Path $Root "runtime\pdf") (Join-Path $Payload "pdf")
Copy-Folder (Join-Path $Root "runtime\image") (Join-Path $Payload "image")
Copy-Folder (Join-Path $Root "runtime\fonts") (Join-Path $Payload "fonts")
Copy-Folder (Join-Path $Root "runtime\licenses") (Join-Path $Payload "licenses")
if (-not $NoPaddle) {
    Copy-Folder (Join-Path $Root "runtime\paddle") (Join-Path $Payload "paddle")
}

$Required = @(
    "TextBridge.exe",
    "textbridge-cli.exe",
    "textbridge.cmd",
    "pdf\pdftoppm.exe",
    "pdf\pdftotext.exe",
    "help\index.html",
    "help\ar\index.html",
    "licenses"
)
if (-not $NoPaddle) {
    $Required += "paddle\python\python.exe"
    $Required += "paddle\worker.py"
    $Required += "paddle\models\PP-OCRv5_mobile_det\inference.pdiparams"
}
foreach ($relative in $Required) {
    if (-not (Test-Path -LiteralPath (Join-Path $Payload $relative))) {
        throw "The assembled payload is incomplete: $relative"
    }
}

# A small, human-readable record. It contains no machine-specific data and no secrets.
$info = @(
    "TextBridge build $Version",
    "Built: $([DateTime]::UtcNow.ToString('u'))",
    "Python: $(& $Python -c 'import sys; print(sys.version.split()[0])')",
    "PyInstaller: $(& $Python -m PyInstaller --version)",
    "Paddle staged in this build (the Custom setup can omit it): $(-not $NoPaddle)",
    "Command line: textbridge-cli.exe (wrapper: textbridge.cmd)",
    "What was actually installed is recorded in INSTALLED-COMPONENTS.txt.",
    "Published: no",
    "Signed: no",
    ""
)
$info | Set-Content -LiteralPath (Join-Path $Payload "BUILD-INFO.txt") -Encoding UTF8

Write-Host "Application staged at $Payload"

if ($SkipInstaller) {
    Write-Host "Skipping the installer (requested)."
    exit 0
}

$InnoCandidates = @()
foreach ($base in @(${env:ProgramFiles(x86)}, $env:ProgramFiles, (Join-Path $env:LOCALAPPDATA "Programs"))) {
    if ($base) {
        $InnoCandidates += (Join-Path $base "Inno Setup 7\ISCC.exe")
        $InnoCandidates += (Join-Path $base "Inno Setup 6\ISCC.exe")
    }
}
$OnPath = Get-Command ISCC.exe -ErrorAction SilentlyContinue
if ($OnPath) {
    $InnoCandidates += $OnPath.Source
}
$InnoCandidates += (Join-Path $Root ".tools\inno\ISCC.exe")
$InnoCandidates = @($InnoCandidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) })

if (-not $InnoCandidates) {
    Write-Host "Inno Setup 6 (ISCC.exe) was not found. The application payload is ready, but the installer was not built."
    Write-Host "Install Inno Setup 6 from https://jrsoftware.org/isdl.php, then run this script again."
    exit 2
}

$ISCC = $InnoCandidates[0]
$InnoArgs = @("/DMyAppVersion=$Version")
$Arabic = Join-Path (Split-Path -Parent $ISCC) "Languages\Arabic.isl"
if (Test-Path -LiteralPath $Arabic) {
    $InnoArgs += "/DArabicMessagesFile=compiler:Languages\Arabic.isl"
    Write-Host "Arabic installer messages: $Arabic"
}
Write-Host "Building the installer with $ISCC..."
& $ISCC @InnoArgs (Join-Path $PSScriptRoot "TextBridge.iss")
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup failed with exit code $LASTEXITCODE."
}

$Installer = Join-Path $BuildRoot "TextBridge-Setup-$Version.exe"
if (-not (Test-Path -LiteralPath $Installer)) {
    throw "Inno Setup did not produce $Installer."
}
$hash = (Get-FileHash -LiteralPath $Installer -Algorithm SHA256).Hash.ToLowerInvariant()
$size = (Get-Item -LiteralPath $Installer).Length
"$hash  TextBridge-Setup-$Version.exe" | Set-Content -LiteralPath (Join-Path $BuildRoot "SHA256SUMS.txt") -Encoding ASCII
Write-Host "Installer: $Installer"
Write-Host "Bytes:     $size"
Write-Host "SHA-256:   $hash"
Write-Host "Nothing was published, signed or uploaded."
