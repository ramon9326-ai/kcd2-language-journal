[CmdletBinding()]
param(
    [string]$GameDir = "D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2"
)
$ErrorActionPreference = 'Stop'
$srcDir = $PSScriptRoot
$cpp = Join-Path $srcDir 'KCD2_JournalBridge.cpp'
$outAsi = Join-Path $srcDir 'KCD2_JournalBridge.asi'
$vcvars = 'C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat'
if (-not (Test-Path $vcvars)) {
    throw "VS2019 vcvars64.bat not found at $vcvars"
}

$objDir = Join-Path $srcDir 'obj'
New-Item -ItemType Directory -Path $objDir -Force | Out-Null

$cmd = "`"$vcvars`" >nul && cl.exe /nologo /O2 /MT /EHsc /std:c++17 /LD /Fo`"$objDir\\`" /Fe`"$outAsi`" `"$cpp`" /link /DLL"
cmd /c $cmd
if ($LASTEXITCODE -ne 0) {
    throw "cl.exe failed with exit code $LASTEXITCODE"
}

$destDir = Join-Path $GameDir 'Bin\Win64MasterMasterSteamPGO'
if (Test-Path $destDir) {
    $destAsi = Join-Path $destDir 'KCD2_JournalBridge.asi'
    Copy-Item -LiteralPath $outAsi -Destination $destAsi -Force
    Write-Host "Installed ASI plugin to: $destAsi"
}
Write-Host "Built ASI plugin: $outAsi"
