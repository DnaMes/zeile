# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 André Semek (erdlabs)
# Build the Windows x64 packages on a Windows machine (nothing is cross-compiled):
#   dist\zeile-<version>-windows-x64-portable.zip   one-dir PyInstaller build, runs from any folder
#   dist\zeile-<version>-windows-x64-setup.exe      Inno Setup per-user installer
# Needs the packages from packaging\desktop\requirements.txt; Inno Setup is installed
# through Chocolatey when the machine does not have it (windows-latest does).
param([Parameter(Mandatory = $true)][string]$Version)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $root

python -m PyInstaller --noconfirm --clean --distpath dist --workpath build\pyinstaller packaging\desktop\zeile.spec
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
$app = Join-Path $root 'dist\zeile'
Copy-Item LICENSE, PRIVACY.md -Destination $app

# portable: a folder with the exe, unzip anywhere. Settings live in %APPDATA%\zeile.
$name = "zeile-$Version-windows-x64-portable"
$stage = Join-Path $root "build\$name"
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Path $stage | Out-Null
Copy-Item -Recurse $app (Join-Path $stage $name)
$zip = Join-Path $root "dist\$name.zip"
if (Test-Path $zip) { Remove-Item -Force $zip }
7z a -tzip -mx=9 $zip (Join-Path $stage $name) | Out-Null
if ($LASTEXITCODE -ne 0) { throw '7z failed' }

# installer
$iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $iscc) {
    $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $iscc) {
    choco install innosetup -y --no-progress
    if ($LASTEXITCODE -ne 0) { throw "choco install innosetup failed ($LASTEXITCODE)" }
    $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
}
& $iscc "/DAppVersion=$Version" "/DSourceDir=$app" "/DOutputDir=$(Join-Path $root 'dist')" packaging\windows\zeile.iss
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup failed' }

Get-ChildItem dist -File | Format-Table Name, Length
