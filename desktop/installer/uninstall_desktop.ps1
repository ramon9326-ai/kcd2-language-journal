[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs\KCD2LanguageJournal'),
    [string]$DesktopDir = ([Environment]::GetFolderPath('Desktop')),
    [string]$StartMenuDir = (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'),
    [switch]$RemoveUserData
)
$ErrorActionPreference = 'Stop'

foreach ($dir in @($DesktopDir, $StartMenuDir)) {
    if ($dir) {
        $lnk = Join-Path $dir 'KCD2 Language Journal.lnk'
        if (Test-Path -LiteralPath $lnk) {
            Remove-Item -LiteralPath $lnk -Force
        }
    }
}

if (Test-Path -LiteralPath $InstallDir) {
    Remove-Item -LiteralPath $InstallDir -Recurse -Force
}

if ($RemoveUserData) {
    $dataDir = Join-Path $env:LOCALAPPDATA 'KCD2LanguageJournal'
    if (Test-Path -LiteralPath $dataDir) {
        Remove-Item -LiteralPath $dataDir -Recurse -Force
    }
}

Write-Host "Uninstalled KCD2 Language Journal Desktop (user data preserved unless -RemoveUserData was passed)."
