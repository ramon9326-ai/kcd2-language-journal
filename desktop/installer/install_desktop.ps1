[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs\KCD2LanguageJournal'),
    [string]$DesktopDir = ([Environment]::GetFolderPath('Desktop')),
    [string]$StartMenuDir = (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'),
    [bool]$CreateDesktopShortcut = $true,
    [bool]$CreateStartMenuShortcut = $true,
    [switch]$NoPrompt
)
$ErrorActionPreference = 'Stop'
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))

if (-not $NoPrompt) {
    $ans = Read-Host "Установить KCD2 Language Journal Desktop в '$InstallDir' и создать ярлык на рабочем столе? [Y/n]"
    if ($ans -match '^[nNнН]') {
        $CreateDesktopShortcut = $false
    }
}

New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null

$exeSrc = Join-Path $projectRoot 'desktop\dist\KCD2LanguageJournalDesktop.exe'
$exeDst = Join-Path $InstallDir 'KCD2LanguageJournalDesktop.exe'
$useFrozenExe = Test-Path -LiteralPath $exeSrc

if ($useFrozenExe) {
    Copy-Item -LiteralPath $exeSrc -Destination $exeDst -Force
    $assetsSrc = Join-Path $projectRoot 'desktop\assets'
    $assetsDst = Join-Path $InstallDir 'desktop\assets'
    if (Test-Path -LiteralPath $assetsSrc) {
        New-Item -ItemType Directory -Path $assetsDst -Force | Out-Null
        Get-ChildItem -LiteralPath $assetsSrc -File | Copy-Item -Destination $assetsDst -Force
    }
} else {
    # Copy ONLY own application code (never copy game .pak, .ogg, or user storage)
    $copyDirs = @('tools', 'locales')
    foreach ($d in $copyDirs) {
        $src = Join-Path $projectRoot $d
        $dst = Join-Path $InstallDir $d
        if (Test-Path -LiteralPath $src) {
            if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Recurse -Force }
            Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force
        }
    }

    # Install ONLY Python runtime sources and small assets; never bundle PyInstaller build outputs.
    $deskDst = Join-Path $InstallDir 'desktop'
    New-Item -ItemType Directory -Path $deskDst -Force | Out-Null
    foreach ($f in @('app.py', 'requirements.txt')) {
        Copy-Item -LiteralPath (Join-Path $projectRoot "desktop\$f") -Destination (Join-Path $deskDst $f) -Force
    }
    $assetsSrc = Join-Path $projectRoot 'desktop\assets'
    if (Test-Path -LiteralPath $assetsSrc) {
        $assetsDst = Join-Path $deskDst 'assets'
        New-Item -ItemType Directory -Path $assetsDst -Force | Out-Null
        Get-ChildItem -LiteralPath $assetsSrc -File | Copy-Item -Destination $assetsDst -Force
    }

    $workerSrc = Join-Path $projectRoot 'experiments\04-player-controls'
    $workerDst = Join-Path $InstallDir 'experiments\04-player-controls'
    New-Item -ItemType Directory -Path $workerDst -Force | Out-Null
    foreach ($f in @('audio_worker.py', 'audio_probe.py')) {
        $fp = Join-Path $workerSrc $f
        if (Test-Path -LiteralPath $fp) {
            Copy-Item -LiteralPath $fp -Destination (Join-Path $workerDst $f) -Force
        }
    }

    # Clean up any __pycache__ inside InstallDir
    Get-ChildItem -LiteralPath $InstallDir -Directory -Recurse -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force

    # Write hidden launcher VBS inside InstallDir
    $vbsPath = Join-Path $InstallDir 'Launch_Desktop.vbs'
    $vbsBody = @"
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = baseDir
pyw = "C:\Python314\pythonw.exe"
If Not fso.FileExists(pyw) Then pyw = "pythonw.exe"
shell.Run """" & pyw & """ -X utf8 """ & baseDir & "\desktop\app.py""", 1, False
"@
    [IO.File]::WriteAllText($vbsPath, $vbsBody, [Text.UTF8Encoding]::new($false))
}

# Copy uninstaller into InstallDir
$uninstSrc = Join-Path $PSScriptRoot 'uninstall_desktop.ps1'
$uninstDst = Join-Path $InstallDir 'uninstall_desktop.ps1'
Copy-Item -LiteralPath $uninstSrc -Destination $uninstDst -Force

$wsh = New-Object -ComObject WScript.Shell
$iconPath = Join-Path $InstallDir 'desktop\assets\kcd2_journal.ico'
$createdShortcuts = @()
if ($CreateDesktopShortcut -and $DesktopDir) {
    New-Item -ItemType Directory -Path $DesktopDir -Force | Out-Null
    $lnkPath = Join-Path $DesktopDir 'KCD2 Language Journal.lnk'
    $sc = $wsh.CreateShortcut($lnkPath)
    if ($useFrozenExe) {
        $sc.TargetPath = $exeDst
        $sc.Arguments = ''
    } else {
        $sc.TargetPath = 'wscript.exe'
        $sc.Arguments = "`"$vbsPath`""
    }
    $sc.WorkingDirectory = $InstallDir
    $sc.Description = 'KCD2 Language Journal Desktop'
    if (Test-Path -LiteralPath $iconPath) { $sc.IconLocation = "$iconPath, 0" }
    $sc.Save()
    $createdShortcuts += $lnkPath
}
if ($CreateStartMenuShortcut -and $StartMenuDir) {
    New-Item -ItemType Directory -Path $StartMenuDir -Force | Out-Null
    $smPath = Join-Path $StartMenuDir 'KCD2 Language Journal.lnk'
    $sc = $wsh.CreateShortcut($smPath)
    if ($useFrozenExe) {
        $sc.TargetPath = $exeDst
        $sc.Arguments = ''
    } else {
        $sc.TargetPath = 'wscript.exe'
        $sc.Arguments = "`"$vbsPath`""
    }
    $sc.WorkingDirectory = $InstallDir
    $sc.Description = 'KCD2 Language Journal Desktop'
    if (Test-Path -LiteralPath $iconPath) { $sc.IconLocation = "$iconPath, 0" }
    $sc.Save()
    $createdShortcuts += $smPath
}

$manifest = @{
    app = 'KCD2 Language Journal Desktop'
    installed_at = (Get-Date -Format 's')
    install_dir = $InstallDir
    shortcuts = $createdShortcuts
    files = @(Get-ChildItem -LiteralPath $InstallDir -File -Recurse | ForEach-Object {
        @{
            path = $_.FullName.Substring($InstallDir.Length + 1).Replace('\', '/')
            sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        }
    })
}
[IO.File]::WriteAllText((Join-Path $InstallDir 'install_manifest.json'), ($manifest | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
Write-Host "Installed KCD2 Language Journal Desktop to: $InstallDir"
