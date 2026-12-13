[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs\KCD2LanguageJournal'),
    [string]$DesktopDir = ([Environment]::GetFolderPath('Desktop')),
    [string]$StartMenuDir = (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'),
    [string]$GameDir = '',
    [string]$DataDir = '',
    [string]$SteamPath = '',
    [bool]$CreateDesktopShortcut = $true,
    [bool]$CreateStartMenuShortcut = $true,
    [switch]$SkipGameComponents,
    [switch]$InstallScaleformMod,
    [switch]$ConfigureSteam,
    [switch]$PromptSteamIfRunning,
    [switch]$OfflineOnly,
    [switch]$AllowSourceFallback,
    [switch]$NoPrompt
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

if ($PromptSteamIfRunning -and -not $NoPrompt) {
    while ($true) {
        $steamRunning = @(Get-Process -Name 'steam' -ErrorAction SilentlyContinue).Count -gt 0
        if (-not $steamRunning) {
            $ConfigureSteam = $true
            break
        }
        Write-Host ''
        Write-Host '[ВНИМАНИЕ / WARNING] Сейчас запущен Steam.'
        Write-Host 'Пока Steam открыт, он перезаписывает свои настройки при выходе и не даёт безопасно прописать параметры запуска игры.'
        Write-Host 'Steam is currently running and blocks safe LaunchOptions integration.'
        Write-Host ''
        Write-Host 'Выберите действие / Choose an action:'
        Write-Host '  [1] Я закрыл Steam — проверить снова и продолжить со Steam-интеграцией'
        Write-Host '      I closed Steam — re-check and continue with Steam integration'
        Write-Host '  [2] Продолжить без интеграции Steam (можно включить позже кнопкой "Steam" в окне журнала)'
        Write-Host '      Continue without Steam integration (can enable later via the "Steam" button)'
        Write-Host '  [3] Отменить установку / Cancel installation'
        Write-Host ''
        $steamChoice = (Read-Host 'Ваш выбор / Your choice [1/2/3]').Trim()
        if ($steamChoice -eq '1') {
            continue
        }
        elseif ($steamChoice -eq '2') {
            $ConfigureSteam = $false
            break
        }
        elseif ($steamChoice -eq '3') {
            Write-Host 'Установка отменена. Закройте Steam и запустите установщик снова.'
            Write-Host 'Installation cancelled. Close Steam and run the installer again.'
            exit 0
        }
        else {
            Write-Host 'Введите 1, 2 или 3 / Enter 1, 2, or 3.'
        }
    }
}
. (Join-Path $PSScriptRoot 'maintenance.ps1')

$isBundledRoot = Test-Path -LiteralPath (Join-Path $PSScriptRoot 'KCD2LanguageJournalDesktop.exe')
$bundleRoot = if ($isBundledRoot) { $PSScriptRoot } else { [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..')) }
$resolvedDataDir = if ($DataDir) { $DataDir } elseif ($env:KCDLJ_DATA_DIR) { $env:KCDLJ_DATA_DIR } else { Join-Path $env:LOCALAPPDATA 'KCD2LanguageJournal' }

$InstallDir = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
Assert-KcdUnlinkedPath $InstallDir
$manifestPath = Join-Path $InstallDir 'install_manifest.json'
$previous = $null
if (Test-Path -LiteralPath $manifestPath) {
    Assert-KcdUnlinkedPath $manifestPath
    $previous = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($previous.install_dir -ne $InstallDir -or $previous.app -ne 'KCD2 Language Journal Desktop') {
        throw "Invalid installation manifest: $manifestPath"
    }
    if (-not $DataDir -and $previous.data_dir) { $resolvedDataDir = [string]$previous.data_dir }
    if (-not $SteamPath -and $previous.steam_path) { $SteamPath = [string]$previous.steam_path }
}
$resolvedDataDir = [IO.Path]::GetFullPath($resolvedDataDir).TrimEnd('\')
if ($GameDir) { $GameDir = [IO.Path]::GetFullPath($GameDir).TrimEnd('\') }
Assert-KcdDisjointDirectories $InstallDir $resolvedDataDir $GameDir
Assert-KcdUnlinkedPath $resolvedDataDir
if ($InstallScaleformMod -and $SkipGameComponents) { throw 'Scaleform requires game component installation.' }
if (-not $SkipGameComponents -and (Get-Process -Name KingdomCome -ErrorAction SilentlyContinue)) {
    throw 'Close Kingdom Come: Deliverance II before installing or updating game components.'
}

if (-not $NoPrompt) {
    $defaultInstallDir = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'Programs\KCD2LanguageJournal')).TrimEnd('\')
    $defaultManifestPath = Join-Path $defaultInstallDir 'install_manifest.json'
    $defaultPrev = $null
    if (Test-Path -LiteralPath $defaultManifestPath) {
        try {
            $candPrev = Get-Content -LiteralPath $defaultManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($candPrev.app -eq 'KCD2 Language Journal Desktop') { $defaultPrev = $candPrev }
        }
        catch { }
    }

    while ($true) {
        Write-Host ""
        if ($defaultPrev) {
            Write-Host "[INFO] В папке по умолчанию найдена установленная версия / Existing default install: $defaultInstallDir (v$($defaultPrev.version))"
        }
        Write-Host "Будет установлено / Components to install:"
        Write-Host "  - Приложение / Application: $InstallDir\KCD2LanguageJournalDesktop.exe (+ _internal, licenses, Uninstall_KCD2_Language_Journal.bat)"
        Write-Host "  - Данные пользователя / User data: $resolvedDataDir"
        if (-not $SkipGameComponents) {
            $gHint = if ($GameDir) { $GameDir } elseif ($resolvedGameDir) { $resolvedGameDir } else { 'автопоиск Steam KCD2 / auto-detect' }
            Write-Host "  - Игровые модули / Game ASI helpers: lj_sfw_flush.asi, KCD2_JournalBridge.asi ($gHint)"
        }
        if ($ConfigureSteam) {
            Write-Host "  - Интеграция Steam / Steam LaunchOptions: включить (--steam-launch)"
        }
        if ($CreateDesktopShortcut -or $CreateStartMenuShortcut) {
            Write-Host "  - Ярлыки / Shortcuts: Desktop=$CreateDesktopShortcut, StartMenu=$CreateStartMenuShortcut"
        }
        Write-Host ""
        Write-Host "Выберите действие / Choose an action:"
        Write-Host "  [1] Установить по указанному пути / Install here: $InstallDir"
        Write-Host "  [2] Выбрать другую папку установки / Choose a custom install folder (например / e.g. D:\KCD2LanguageJournal)"
        Write-Host "  [3] Отменить установку / Cancel installation"
        Write-Host ""
        $ans = (Read-Host "Ваш выбор / Your choice [1/2/3]").Trim()
        if ($ans -eq '1' -or $ans -match '^[yYдД]$') {
            break
        }
        elseif ($ans -eq '2') {
            $customRaw = (Read-Host "Введите полный путь к папке / Enter full folder path (e.g. D:\KCD2LanguageJournal)").Trim().Trim('"')
            if (-not $customRaw) {
                Write-Host "Путь не может быть пустым / Path cannot be empty."
                continue
            }
            try {
                $customDir = [IO.Path]::GetFullPath($customRaw).TrimEnd('\')
                Assert-KcdUnlinkedPath $customDir
                Assert-KcdDisjointDirectories $customDir $resolvedDataDir $GameDir
            }
            catch {
                Write-Warning "Некорректный путь / Invalid path: $_"
                continue
            }
            $InstallDir = $customDir
            $manifestPath = Join-Path $InstallDir 'install_manifest.json'
            $previous = $null
            if (Test-Path -LiteralPath $manifestPath) {
                Assert-KcdUnlinkedPath $manifestPath
                $previous = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($previous.install_dir -ne $InstallDir -or $previous.app -ne 'KCD2 Language Journal Desktop') {
                    throw "Invalid installation manifest: $manifestPath"
                }
                if (-not $DataDir -and $previous.data_dir) { $resolvedDataDir = [string]$previous.data_dir }
                if (-not $SteamPath -and $previous.steam_path) { $SteamPath = [string]$previous.steam_path }
            }
            if ($defaultPrev -and ($InstallDir.ToLowerInvariant() -ne $defaultInstallDir.ToLowerInvariant())) {
                Write-Host ""
                Write-Host "[ВНИМАНИЕ / WARNING] По пути по умолчанию уже установлена версия $($defaultPrev.version): $defaultInstallDir"
                Write-Host "  [1] Удалить старую установку из пути по умолчанию (данные пользователя и Steam сохранятся) и продолжить"
                Write-Host "      Uninstall default copy first (keeps user data and Steam) and continue"
                Write-Host "  [2] Оставить старую установку и продолжить в новую папку"
                Write-Host "      Keep default copy and continue to new folder"
                Write-Host "  [3] Отменить / Cancel"
                $oldAns = (Read-Host "Ваш выбор / Your choice [1/2/3]").Trim()
                if ($oldAns -eq '1') {
                    $oldUninst = Join-Path $defaultInstallDir 'uninstall_desktop.ps1'
                    if (Test-Path -LiteralPath $oldUninst) {
                        & powershell -NoProfile -ExecutionPolicy Bypass -File $oldUninst -InstallDir $defaultInstallDir -DataDir $resolvedDataDir -KeepSteamIntegration
                        if ($LASTEXITCODE -ne 0) { throw "Failed to remove previous default installation at $defaultInstallDir" }
                        $defaultPrev = $null
                    }
                }
                elseif ($oldAns -eq '3') {
                    return
                }
            }
            continue
        }
        elseif ($ans -eq '3' -or $ans -match '^[nNнН]$') {
            return
        }
        else {
            Write-Host "Введите 1, 2 или 3 / Enter 1, 2, or 3."
        }
    }
}
Write-Host "[1/4] Подготовка и проверка файлов..."

$journalPath = Join-Path $InstallDir '.kcdlj-update-transaction.json'
if (Test-Path -LiteralPath $journalPath) {
    $recoverExe = Join-Path $InstallDir 'KCD2LanguageJournalDesktop.exe'
    $running = @(Get-CimInstance Win32_Process -Filter "Name='KCD2LanguageJournalDesktop.exe'" | Where-Object { $_.ExecutablePath -eq $recoverExe })
    if ($running.Count) { throw 'Close Language Journal and its Supervisor before recovering the interrupted update.' }
    Invoke-KcdRecoverUpdate $InstallDir
    Write-Host 'Interrupted update recovered and verified.'
    $previous = $null
    if (Test-Path -LiteralPath $manifestPath) {
        Assert-KcdUnlinkedPath $manifestPath
        $previous = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($previous.install_dir -ne $InstallDir -or $previous.app -ne 'KCD2 Language Journal Desktop') {
            throw "Invalid installation manifest: $manifestPath"
        }
        if (-not $DataDir -and $previous.data_dir) { $resolvedDataDir = [string]$previous.data_dir }
        if (-not $SteamPath -and $previous.steam_path) { $SteamPath = [string]$previous.steam_path }
        $resolvedDataDir = [IO.Path]::GetFullPath($resolvedDataDir).TrimEnd('\')
        Assert-KcdDisjointDirectories $InstallDir $resolvedDataDir $GameDir
        Assert-KcdUnlinkedPath $resolvedDataDir
    }
}

$normInstall = $InstallDir.ToLowerInvariant()
$exeDst = Join-Path $InstallDir 'KCD2LanguageJournalDesktop.exe'
Assert-KcdUnlinkedPath $exeDst

function Write-InstallManifest {
    param($Value)
    $tempManifest = "$manifestPath.$PID.tmp"
    [IO.File]::WriteAllText($tempManifest, ($Value | ConvertTo-Json -Depth 8), [Text.UTF8Encoding]::new($false))
    if ([IO.File]::Exists($manifestPath)) {
        [IO.File]::Replace($tempManifest, $manifestPath, [NullString]::Value)
    }
    else {
        [IO.File]::Move($tempManifest, $manifestPath)
    }
}

if ($previous) {
    $history = Join-Path $resolvedDataDir 'install_manifests'
    New-Item -ItemType Directory -Path $history -Force | Out-Null
    $stamp = (Get-Date -Format 'yyyyMMdd_HHmmssfff') + '_' + $PID
    Copy-Item -LiteralPath $manifestPath -Destination (Join-Path $history "$stamp.json")
}

New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null

$exeSrc = if ($isBundledRoot) {
    Join-Path $bundleRoot 'KCD2LanguageJournalDesktop.exe'
}
else {
    Join-Path $bundleRoot 'desktop\dist\KCD2LanguageJournalDesktop.exe'
}
$exeDst = Join-Path $InstallDir 'KCD2LanguageJournalDesktop.exe'
$useFrozenExe = Test-Path -LiteralPath $exeSrc
$runtimeSource = Join-Path (Split-Path -Parent $exeSrc) '_internal'
$useOneDir = Test-Path -LiteralPath $runtimeSource -PathType Container
$runtimeFiles = @()
$modifiedLibraries = @{}

if ($useFrozenExe) {
    $srcHash = (Get-FileHash -LiteralPath $exeSrc -Algorithm SHA256).Hash.ToLowerInvariant()
    $dstHash = if (Test-Path -LiteralPath $exeDst) { (Get-FileHash -LiteralPath $exeDst -Algorithm SHA256).Hash.ToLowerInvariant() } else { '' }
    $priorExe = $previous.files | Where-Object { $_.path -eq 'KCD2LanguageJournalDesktop.exe' } | Select-Object -First 1
    if ($dstHash) {
        if ($dstHash -ne $srcHash -and $dstHash -ne $priorExe.sha256) {
            throw "Installed EXE differs from its manifest. Retained: $exeDst"
        }
        Stop-KcdJournalForMaintenance $exeDst $resolvedDataDir $previous.version
    }
    if ($useOneDir) {
        $runtimeDest = Join-Path $InstallDir '_internal'
        $runtimeStage = Join-Path $InstallDir '_internal.kcdlj-staged'
        $runtimeBackup = Join-Path $InstallDir '_internal.kcdlj-previous'
        foreach ($path in @($runtimeDest, $runtimeStage, $runtimeBackup)) {
            Assert-KcdUnlinkedPath $path
        }
        if ((Test-Path -LiteralPath $runtimeStage) -or (Test-Path -LiteralPath $runtimeBackup)) {
            throw 'A previous interrupted runtime update needs recovery before retrying.'
        }
        if (Test-Path -LiteralPath $runtimeDest) {
            $recorded = @{}
            foreach ($item in $previous.files) {
                if ($item.path -like '_internal/*') { $recorded[$item.path.ToLowerInvariant()] = $item }
            }
            foreach ($file in Get-ChildItem -LiteralPath $runtimeDest -File -Recurse -Force) {
                Assert-KcdUnlinkedPath $file.FullName
                $rel = $file.FullName.Substring($InstallDir.Length + 1).Replace('\', '/').ToLowerInvariant()
                if (-not $recorded.ContainsKey($rel)) {
                    throw "Runtime contains an unowned or modified file: $($file.FullName)"
                }
                $actualHash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
                $oldRecord = $recorded[$rel]
                if ($actualHash -ne $oldRecord.sha256 -or $oldRecord.user_modified -eq $true) {
                    if (-not (Test-KcdReplaceableLgplPath $rel)) { throw "Runtime contains an unowned or modified file: $($file.FullName)" }
                    $modifiedLibraries[$rel] = $actualHash
                    Write-Warning "Preserving user-replaced LGPL library: $($file.FullName)"
                }
                $recorded.Remove($rel)
            }
            if ($recorded.Count) { throw 'Installed runtime is missing files recorded in its manifest.' }
            Get-ChildItem -LiteralPath $runtimeDest -Directory -Recurse -Force | ForEach-Object {
                Assert-KcdUnlinkedPath $_.FullName
            }
        }
        $exeBackup = "$exeDst.kcdlj-previous"
        $exeStage = "$exeDst.kcdlj-staged"
        foreach ($p in @($exeBackup, $exeStage)) {
            Assert-KcdUnlinkedPath $p
            if (Test-Path -LiteralPath $p) { throw "Previous executable transaction file exists: $p" }
        }
        if (-not $previous -and $dstHash) { throw 'An existing executable without a manifest cannot be updated safely.' }
        $expectedRuntime = @(Get-KcdRuntimeSnapshot $runtimeSource)
        if ($isBundledRoot) {
            $notices = Join-Path $bundleRoot 'licenses'
            foreach ($item in @(Get-KcdRuntimeSnapshot $notices)) {
                $expectedRuntime += @{ path = ('licenses/' + $item.path); sha256 = $item.sha256 }
            }
            foreach ($name in @('THIRD_PARTY_LICENSES.md', 'README_BETA.md', 'INDEPENDENT_TESTERS_RU_EN.md')) {
                $sourceDoc = Join-Path $bundleRoot $name
                Assert-KcdUnlinkedPath $sourceDoc
                if (-not (Test-Path -LiteralPath $sourceDoc -PathType Leaf)) { throw "The bundle is missing $name." }
                $expectedRuntime += @{ path = $name; sha256 = (Get-FileHash -LiteralPath $sourceDoc).Hash.ToLowerInvariant() }
            }
        }
        foreach ($relative in @($modifiedLibraries.Keys)) {
            $runtimeRelative = $relative.Substring(10)
            $matchedEntries = @($expectedRuntime | Where-Object { $_.path.ToLowerInvariant() -eq $runtimeRelative })
            if ($matchedEntries.Count -ne 1) { throw "New version has no matching location for user-replaced library: $relative" }
            $matchedEntries[0].sha256 = $modifiedLibraries[$relative]
        }
        $oldManifestBytes = if ($previous) { [IO.File]::ReadAllBytes($manifestPath) } else { [byte[]]@() }
        $transaction = @{
            schema = 1; install_dir = $InstallDir; phase = 'prepared'
            old_manifest_base64 = if ($previous) { [Convert]::ToBase64String($oldManifestBytes) } else { '' }
            old_manifest_sha256 = if ($previous) { Get-KcdBytesSha256 $oldManifestBytes } else { '' }
            old_exe_sha256 = $dstHash; new_exe_sha256 = $srcHash
            new_manifest_sha256 = ''; had_old_runtime = [bool](Test-Path -LiteralPath $runtimeDest)
            new_files = $expectedRuntime
            old_lgpl_overrides = @(foreach ($relative in $modifiedLibraries.Keys) { @{path = $relative; sha256 = $modifiedLibraries[$relative] } })
        }
        Write-KcdTransactionJournal $journalPath $transaction
        try {
            Copy-Item -LiteralPath $runtimeSource -Destination $runtimeStage -Recurse
            # Keep notices in the same staged tree as the runtime so they are
            # hashed, updated and removed by the normal ownership manifest.
            if ($isBundledRoot) {
                $notices = Join-Path $bundleRoot 'licenses'
                if (-not (Test-Path -LiteralPath $notices -PathType Container)) { throw 'The bundle is missing its licenses directory.' }
                Assert-KcdUnlinkedPath $notices
                Get-ChildItem -LiteralPath $notices -Force -Recurse | ForEach-Object { Assert-KcdUnlinkedPath $_.FullName }
                if (Test-Path -LiteralPath (Join-Path $runtimeStage 'licenses')) { throw 'Runtime already contains a licenses directory.' }
                Copy-Item -LiteralPath $notices -Destination $runtimeStage -Recurse
                foreach ($name in @('THIRD_PARTY_LICENSES.md', 'README_BETA.md', 'INDEPENDENT_TESTERS_RU_EN.md')) {
                    $sourceDoc = Join-Path $bundleRoot $name
                    $targetDoc = Join-Path $runtimeStage $name
                    Assert-KcdUnlinkedPath $sourceDoc
                    if (-not (Test-Path -LiteralPath $sourceDoc -PathType Leaf)) { throw "The bundle is missing $name." }
                    if (Test-Path -LiteralPath $targetDoc) { throw "Runtime already contains $name." }
                    Copy-Item -LiteralPath $sourceDoc -Destination $targetDoc
                }
            }
            foreach ($relative in @($modifiedLibraries.Keys)) {
                $path = $relative.Substring(10).Replace('/', '\')
                Copy-Item -LiteralPath (Join-Path $runtimeDest $path) -Destination (Join-Path $runtimeStage $path) -Force
            }
            Assert-KcdRuntimeSnapshot $runtimeStage $expectedRuntime
        }
        catch {
            Invoke-KcdRecoverUpdate $InstallDir
            throw
        }
        $oldMoved = $false
        $newMoved = $false
        try {
            if (Test-Path -LiteralPath $exeDst) { Copy-Item -LiteralPath $exeDst -Destination $exeBackup }
            if (Test-Path -LiteralPath $runtimeDest) {
                Move-Item -LiteralPath $runtimeDest -Destination $runtimeBackup
                $oldMoved = $true
            }
            Move-Item -LiteralPath $runtimeStage -Destination $runtimeDest
            $newMoved = $true
            Copy-Item -LiteralPath $exeSrc -Destination $exeStage
            if ((Get-FileHash -LiteralPath $exeStage).Hash -ne $srcHash) { throw 'Staged executable checksum mismatch.' }
            if ([IO.File]::Exists($exeDst)) { [IO.File]::Replace($exeStage, $exeDst, [NullString]::Value) }
            else { [IO.File]::Move($exeStage, $exeDst) }
            Write-Host "[2/4] Проверка запуска приложения и аудиоворкера..."
            $probe = Invoke-KcdHelper -ExePath $exeDst -Arguments @('--install-helper', '--check-deps', '--data-dir', $resolvedDataDir)
            Read-KcdHelperResult $probe 'Validate new runtime' | Out-Null
            $audioProbe = Invoke-KcdHelper -ExePath $exeDst -Arguments @('--audio-worker') -InputText "{`"command`":`"quit`"}`n"
            $audioResult = Read-KcdHelperResult $audioProbe 'Validate audio runtime'
            if ($audioResult.state -ne 'closed') { throw 'Audio runtime did not exit cleanly.' }
            $runtimeFiles = @(Get-ChildItem -LiteralPath $runtimeDest -File -Recurse | ForEach-Object {
                    $_.FullName.Substring($InstallDir.Length + 1).Replace('\', '/')
                })
            $newFiles = @(
                foreach ($item in $previous.files) {
                    if ($item.path -ne 'KCD2LanguageJournalDesktop.exe' -and $item.path -notlike '_internal/*') {
                        $item
                    }
                }
                foreach ($relative in @('KCD2LanguageJournalDesktop.exe') + $runtimeFiles) {
                    $entry = @{
                        path   = $relative
                        sha256 = (Get-FileHash -LiteralPath (Join-Path $InstallDir $relative) -Algorithm SHA256).Hash.ToLowerInvariant()
                    }
                    if ($modifiedLibraries.ContainsKey($relative.ToLowerInvariant())) { $entry.user_modified = $true }
                    $entry
                }
            )
            $newManifest = @{
                app          = 'KCD2 Language Journal Desktop'
                version      = $KcdReleaseVersion
                installed_at = Get-Date -Format 's'
                install_dir  = $InstallDir
                data_dir     = $resolvedDataDir
                game_dir     = if ($previous) { $previous.game_dir } else { '' }
                steam_path   = $SteamPath
                shortcuts    = if ($previous) { @($previous.shortcuts) } else { @() }
                game_files   = if ($previous) { @($previous.game_files) } else { @() }
                files        = $newFiles
            }
            $manifestBytes = [Text.UTF8Encoding]::new($false).GetBytes(($newManifest | ConvertTo-Json -Depth 8))
            $transaction.new_manifest_sha256 = Get-KcdBytesSha256 $manifestBytes
            Write-KcdTransactionJournal $journalPath $transaction
            Write-InstallManifest $newManifest
            $transaction.phase = 'committed'
            Write-KcdTransactionJournal $journalPath $transaction
            Invoke-KcdRecoverUpdate $InstallDir
        }
        catch {
            if (Test-Path -LiteralPath $journalPath) { Invoke-KcdRecoverUpdate $InstallDir }
            throw
        }
        $dstHash = $srcHash
    }
    if ($dstHash -ne $srcHash) {
        for ($attempt = 1; $attempt -le 15; $attempt++) {
            try {
                $stagedExe = "$exeDst.$PID.tmp"
                Copy-Item -LiteralPath $exeSrc -Destination $stagedExe -Force
                if ([IO.File]::Exists($exeDst)) {
                    [IO.File]::Replace($stagedExe, $exeDst, [NullString]::Value)
                }
                else {
                    [IO.File]::Move($stagedExe, $exeDst)
                }
                break
            }
            catch {
                if ($attempt -ge 15) { throw }
                Start-Sleep -Milliseconds 500
            }
        }
    }
    $compDst = Join-Path $InstallDir 'game_components'
    Assert-KcdUnlinkedPath $compDst
    New-Item -ItemType Directory -Path $compDst -Force | Out-Null
    foreach ($pair in @(
            @{ name = 'lj_sfw_flush.asi'; dev = 'native_sfw_flush\lj_sfw_flush.asi' },
            @{ name = 'KCD2_JournalBridge.asi'; dev = 'tools\native_bridge\KCD2_JournalBridge.asi' }
        )) {
        Assert-KcdUnlinkedPath (Join-Path $compDst $pair.name)
        $c1 = Join-Path $bundleRoot ("game_components\" + $pair.name)
        $c2 = Join-Path $bundleRoot $pair.dev
        if (Test-Path -LiteralPath $c1) {
            Copy-Item -LiteralPath $c1 -Destination (Join-Path $compDst $pair.name) -Force
        }
        elseif (Test-Path -LiteralPath $c2) {
            Copy-Item -LiteralPath $c2 -Destination (Join-Path $compDst $pair.name) -Force
        }
    }
}
else {
    Write-Warning '[DEV SOURCE INSTALL] Standalone EXE not found; installing complete Python source layout.'
    foreach ($d in @('tools', 'locales')) {
        $src = Join-Path $bundleRoot $d
        $dst = Join-Path $InstallDir $d
        if (Test-Path -LiteralPath $src) {
            if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Recurse -Force }
            Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force
        }
    }
    $objDir = Join-Path $InstallDir 'tools\native_bridge\obj'
    if (Test-Path -LiteralPath $objDir) { Remove-Item -LiteralPath $objDir -Recurse -Force }

    $deskDst = Join-Path $InstallDir 'desktop'
    New-Item -ItemType Directory -Path $deskDst -Force | Out-Null
    foreach ($f in @('app.py', 'overlay_controller.py', 'i18n.py', 'widgets.py', 'audio_controller.py', 'process_ipc.py', 'requirements.txt')) {
        $fp = Join-Path $bundleRoot "desktop\$f"
        if (Test-Path -LiteralPath $fp) {
            Copy-Item -LiteralPath $fp -Destination (Join-Path $deskDst $f) -Force
        }
    }
    $mixinsSrc = Join-Path $bundleRoot 'desktop\mixins'
    if (Test-Path -LiteralPath $mixinsSrc) {
        $mixinsDst = Join-Path $deskDst 'mixins'
        if (Test-Path -LiteralPath $mixinsDst) { Remove-Item -LiteralPath $mixinsDst -Recurse -Force }
        Copy-Item -LiteralPath $mixinsSrc -Destination $mixinsDst -Recurse -Force
    }
    $assetsSrc = Join-Path $bundleRoot 'desktop\assets'
    if (Test-Path -LiteralPath $assetsSrc) {
        $assetsDst = Join-Path $deskDst 'assets'
        New-Item -ItemType Directory -Path $assetsDst -Force | Out-Null
        Get-ChildItem -LiteralPath $assetsSrc -File | Copy-Item -Destination $assetsDst -Force
    }

    Get-ChildItem -LiteralPath $InstallDir -Directory -Recurse -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force

    $vbsPath = Join-Path $InstallDir 'Launch_Desktop.vbs'
    $vbsBody = @"
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = baseDir
pyw = "pythonw.exe"
On Error Resume Next
Set exec = shell.Exec("cmd.exe /c where pythonw.exe 2>nul")
If Err.Number = 0 Then
    firstLine = Trim(exec.StdOut.ReadLine())
    If firstLine <> "" And fso.FileExists(firstLine) Then pyw = firstLine
End If
On Error GoTo 0
shell.Run """" & pyw & """ -X utf8 """ & baseDir & "\desktop\app.py""", 1, False
"@
    [IO.File]::WriteAllText($vbsPath, $vbsBody, [Text.UTF8Encoding]::new($false))
}

$uninstSrc = Join-Path $PSScriptRoot 'uninstall_desktop.ps1'
$uninstDst = Join-Path $InstallDir 'uninstall_desktop.ps1'
Assert-KcdUnlinkedPath $uninstDst
Copy-Item -LiteralPath $uninstSrc -Destination $uninstDst -Force
$uninstBatDst = Join-Path $InstallDir 'Uninstall_KCD2_Language_Journal.bat'
Assert-KcdUnlinkedPath $uninstBatDst
$uninstBatBody = @(
    '@echo off'
    'chcp 65001 >nul'
    'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall_desktop.ps1"'
    'pause'
) -join "`r`n"
[IO.File]::WriteAllText($uninstBatDst, ($uninstBatBody + "`r`n"), [Text.UTF8Encoding]::new($false))
Assert-KcdUnlinkedPath (Join-Path $InstallDir 'maintenance.ps1')
$maintenance = Join-Path $PSScriptRoot 'maintenance.ps1'
Copy-Item -LiteralPath $maintenance -Destination (Join-Path $InstallDir 'maintenance.ps1') -Force

$gameFiles = @()
if ($previous -and $previous.game_files) { $gameFiles = @($previous.game_files) }
$resolvedGameDir = if ($previous -and $previous.game_dir) { [string]$previous.game_dir } else { '' }
function Save-CurrentInstallation {
    param([string[]]$Shortcuts = @())
    $trackedPaths = @('KCD2LanguageJournalDesktop.exe', 'uninstall_desktop.ps1', 'Uninstall_KCD2_Language_Journal.bat', 'maintenance.ps1',
        'game_components/lj_sfw_flush.asi', 'game_components/KCD2_JournalBridge.asi')
    $trackedPaths += $runtimeFiles
    if (-not $useFrozenExe) {
        $trackedPaths = @(Get-ChildItem -LiteralPath $InstallDir -File -Recurse |
            Where-Object FullName -ne $manifestPath |
            ForEach-Object { $_.FullName.Substring($InstallDir.Length + 1).Replace('\', '/') })
    }
    $files = @(
        foreach ($rel in $trackedPaths) {
            $path = Join-Path $InstallDir $rel
            if (Test-Path -LiteralPath $path -PathType Leaf) {
                $entry = @{ path = $rel; sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() }
                if ($modifiedLibraries.ContainsKey($rel.ToLowerInvariant())) { $entry.user_modified = $true }
                $entry
            }
        }
    )
    foreach ($oldFile in $previous.files) {
        if ($oldFile.path -in @('desktop/assets/hare_back.png', 'desktop/assets/kcd2_journal.ico', 'desktop/assets/kcd2_journal_icon.png')) {
            $files += $oldFile
        }
    }
    Write-InstallManifest @{
        app          = 'KCD2 Language Journal Desktop'
        version      = $KcdReleaseVersion
        installed_at = Get-Date -Format 's'
        install_dir  = $InstallDir
        data_dir     = $resolvedDataDir
        game_dir     = $resolvedGameDir
        steam_path   = $SteamPath
        shortcuts    = @( $Shortcuts + @($previous.shortcuts) | Where-Object { $_ } | Select-Object -Unique )
        game_files   = $gameFiles
        files        = $files
    }
}
if ($useFrozenExe) {
    $prevDataEnv = $env:KCDLJ_DATA_DIR
    $env:KCDLJ_DATA_DIR = $resolvedDataDir
    try {
        if (-not $SkipGameComponents -and $GameDir) {
            if ($gameFiles.Count -and $resolvedGameDir -ne $GameDir) {
                throw 'Uninstall the tracked components from the previous KCD2 directory before selecting another.'
            }
            $resolvedGameDir = $GameDir
        }
        elseif (-not $SkipGameComponents -and -not $resolvedGameDir) {
            $detRes = Invoke-KcdHelper -ExePath $exeDst -Arguments @('--install-helper', '--detect-game', '--data-dir', $resolvedDataDir)
            $det = Read-KcdHelperResult $detRes 'Game detection'
            if ($det.installations) {
                $validGame = $det.installations | Where-Object { $_.valid } | Select-Object -First 1
                if ($validGame) { $resolvedGameDir = [string]$validGame.game_dir }
            }
        }

        Assert-KcdDisjointDirectories $InstallDir $resolvedDataDir $resolvedGameDir
        if (-not $SkipGameComponents -and $resolvedGameDir) {
            Write-Host "[3/4] Установка и проверка игровых компонентов ($resolvedGameDir)..."
            $depRes = Invoke-KcdHelper -ExePath $exeDst -Arguments @('--install-helper', '--check-deps', '--game-dir', $resolvedGameDir, '--source-root', $InstallDir, '--data-dir', $resolvedDataDir)
            $dep = Read-KcdHelperResult $depRes 'Check game dependencies'
            if ($dep.game) {
                if ($dep.game.valid) {
                    $deployArgs = @('--install-helper', '--deploy-game', '--game-dir', $resolvedGameDir, '--source-root', $InstallDir, '--data-dir', $resolvedDataDir)
                    if ($InstallScaleformMod) { $deployArgs += '--install-scaleform' }
                    if ($previous) { $deployArgs += @('--manifest', $manifestPath) }
                    $deployRes = Invoke-KcdHelper -ExePath $exeDst -Arguments $deployArgs
                    $deployObj = Read-KcdHelperResult $deployRes 'Install game components'
                    $merged = @{}
                    foreach ($entry in $gameFiles) { $merged[$entry.rel] = $entry }
                    foreach ($entry in $deployObj.installed_files) { $merged[$entry.rel] = $entry }
                    $gameFiles = @($merged.Values)
                    $resolvedGameDir = [string]$deployObj.game_dir
                    Save-CurrentInstallation
                    $depAfterRes = Invoke-KcdHelper -ExePath $exeDst -Arguments @('--install-helper', '--check-deps', '--game-dir', $resolvedGameDir, '--source-root', $InstallDir, '--data-dir', $resolvedDataDir)
                    $dep = Read-KcdHelperResult $depAfterRes 'Verify game dependencies'
                    Write-Host "KCD2 detected: $resolvedGameDir"
                    Write-Host "  dinput8.dll (Ultimate ASI Loader): $($dep.dinput8_dll.status)"
                    Write-Host "  KCD2_SoundFramework.asi: $($dep.sound_framework_asi.status)"
                    Write-Host "  KCD2_SoundFramework.ini (SpeakLog): $($dep.sound_framework_ini.status)"
                    Write-Host "  lj_sfw_flush.asi: $($dep.sfw_flush_asi.status)"
                    Write-Host "  KCD2_JournalBridge.asi: $($dep.journal_bridge_asi.status)"
                    if ($dep.missing_third_party -and $dep.missing_third_party.Count -gt 0) {
                        if (-not $NoPrompt -and -not $OfflineOnly) {
                            $needDinput = ($dep.dinput8_dll.status -eq 'missing')
                            $needSfw = ($dep.sound_framework_asi.status -eq 'missing')
                            Write-Host ""
                            Write-Host "[ВНИМАНИЕ / WARNING] В папке игры не найдены обязательные сторонние компоненты:"
                            if ($needDinput) {
                                Write-Host "  - Ultimate ASI Loader v10.0.4 (x64): https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases/download/v10.0.4/Ultimate-ASI-Loader_x64.zip"
                            }
                            if ($needSfw) {
                                Write-Host "  - KCD2 Sound Framework v1.4.0: https://github.com/tkhquang/KCD2Tools/releases/download/SoundFramework-v1.4.0/KCD2_SoundFramework_v1.4.0.zip"
                            }
                            $dlAns = (Read-Host "Скачать и установить отсутствующие компоненты с GitHub (с проверкой SHA-256) и включить SpeakLog? / Download and install missing dependencies (SHA-256 verified)? [y/N]").Trim()
                            if ($dlAns -match '^[yYдД]') {
                                $pinnedDinputSha = 'aefcb1f8f74bf998c3f0ccf1576174da31bdb07ee37fb332aca184842bb97ffb'
                                $pinnedSfwSha = 'f7ba7f2533165e556f6d03d2ff496cf041b4214c56ec41dc7595d41737aeff54'
                                $binTarget = Join-Path $resolvedGameDir 'Bin\Win64MasterMasterSteamPGO'
                                $dlTmp = Join-Path ([IO.Path]::GetTempPath()) ("kcdlj_deps_" + [Guid]::NewGuid().ToString('N').Substring(0, 8))
                                New-Item -ItemType Directory -Path $dlTmp -Force | Out-Null
                                try {
                                    Add-Type -AssemblyName System.IO.Compression.FileSystem
                                    if ($needDinput -and -not (Test-Path -LiteralPath (Join-Path $binTarget 'dinput8.dll'))) {
                                        $uLoaderZip = Join-Path $dlTmp 'Ultimate-ASI-Loader_x64.zip'
                                        Write-Host "Скачивание Ultimate ASI Loader v10.0.4..."
                                        Invoke-WebRequest -Uri 'https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases/download/v10.0.4/Ultimate-ASI-Loader_x64.zip' -OutFile $uLoaderZip -UseBasicParsing
                                        $uDir = Join-Path $dlTmp 'ual'
                                        [IO.Compression.ZipFile]::ExtractToDirectory($uLoaderZip, $uDir)
                                        $dSrc = Get-ChildItem -LiteralPath $uDir -Recurse -Filter 'dinput8.dll' -File | Select-Object -First 1
                                        if (-not $dSrc) { throw 'dinput8.dll not found in downloaded archive.' }
                                        $dSha = (Get-FileHash -LiteralPath $dSrc.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
                                        if ($dSha -ne $pinnedDinputSha) { throw "dinput8.dll SHA-256 mismatch: $dSha" }
                                        Copy-Item -LiteralPath $dSrc.FullName -Destination (Join-Path $binTarget 'dinput8.dll')
                                        Write-Host "  Установлено / Installed: dinput8.dll (SHA-256 verified)"
                                    }
                                    if ($needSfw -and -not (Test-Path -LiteralPath (Join-Path $binTarget 'KCD2_SoundFramework.asi'))) {
                                        $sfwZip = Join-Path $dlTmp 'KCD2_SoundFramework_v1.4.0.zip'
                                        Write-Host "Скачивание KCD2 Sound Framework v1.4.0..."
                                        Invoke-WebRequest -Uri 'https://github.com/tkhquang/KCD2Tools/releases/download/SoundFramework-v1.4.0/KCD2_SoundFramework_v1.4.0.zip' -OutFile $sfwZip -UseBasicParsing
                                        $sDir = Join-Path $dlTmp 'sfw'
                                        [IO.Compression.ZipFile]::ExtractToDirectory($sfwZip, $sDir)
                                        $asiSrc = Get-ChildItem -LiteralPath $sDir -Recurse -Filter 'KCD2_SoundFramework.asi' -File | Select-Object -First 1
                                        if (-not $asiSrc) { throw 'KCD2_SoundFramework.asi not found in downloaded archive.' }
                                        $asiSha = (Get-FileHash -LiteralPath $asiSrc.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
                                        if ($asiSha -ne $pinnedSfwSha) { throw "KCD2_SoundFramework.asi SHA-256 mismatch: $asiSha" }
                                        Copy-Item -LiteralPath $asiSrc.FullName -Destination (Join-Path $binTarget 'KCD2_SoundFramework.asi')
                                        Write-Host "  Установлено / Installed: KCD2_SoundFramework.asi (SHA-256 verified)"
                                        $iniSrc = Get-ChildItem -LiteralPath $sDir -Recurse -Filter 'KCD2_SoundFramework.ini' -File | Select-Object -First 1
                                        $iniDst = Join-Path $binTarget 'KCD2_SoundFramework.ini'
                                        if ($iniSrc -and -not (Test-Path -LiteralPath $iniDst)) {
                                            Copy-Item -LiteralPath $iniSrc.FullName -Destination $iniDst
                                        }
                                    }
                                    $null = Invoke-KcdHelper -ExePath $exeDst -Arguments @('--install-helper', '--enable-speaklog', '--game-dir', $resolvedGameDir, '--data-dir', $resolvedDataDir)
                                    $depAfterDl = Invoke-KcdHelper -ExePath $exeDst -Arguments @('--install-helper', '--check-deps', '--game-dir', $resolvedGameDir, '--source-root', $InstallDir, '--data-dir', $resolvedDataDir)
                                    $dep = Read-KcdHelperResult $depAfterDl 'Verify downloaded dependencies'
                                    Write-Host "  dinput8.dll (Ultimate ASI Loader): $($dep.dinput8_dll.status)"
                                    Write-Host "  KCD2_SoundFramework.asi: $($dep.sound_framework_asi.status)"
                                    Write-Host "  KCD2_SoundFramework.ini (SpeakLog): $($dep.sound_framework_ini.status)"
                                }
                                catch {
                                    Write-Warning "Не удалось автоматически скачать зависимости / Failed to download dependencies: $_"
                                }
                                finally {
                                    Remove-Item -LiteralPath $dlTmp -Recurse -Force -ErrorAction SilentlyContinue
                                }
                            }
                            else {
                                Write-Warning "Без этих компонентов захват живых реплик в игре работать не будет (доступен только просмотр уже сохранённой базы)."
                            }
                        }
                        if ($dep.missing_third_party -and $dep.missing_third_party.Count -gt 0) {
                            Write-Warning "Missing third-party dependencies (MIT, install manually from official GitHub releases):"
                            Write-Host "  - Ultimate ASI Loader: $($dep.dinput8_dll.url)"
                            Write-Host "  - KCD2 Sound Framework: $($dep.sound_framework_asi.url)"
                        }
                    }
                    if (-not $NoPrompt -and $dep.sound_framework_ini -and $dep.sound_framework_ini.status -eq 'speaklog_disabled') {
                        $slAns = (Read-Host "В KCD2_SoundFramework.ini выключен SpeakLog. Включить SpeakLog=* сейчас? / Enable SpeakLog=* now? [Y/n]").Trim()
                        if ($slAns -notmatch '^[nNнН]') {
                            $null = Invoke-KcdHelper -ExePath $exeDst -Arguments @('--install-helper', '--enable-speaklog', '--game-dir', $resolvedGameDir, '--data-dir', $resolvedDataDir)
                            Write-Host "  KCD2_SoundFramework.ini (SpeakLog): enabled"
                        }
                    }
                }
                else {
                    throw "Game directory '$resolvedGameDir' is missing KingdomCome.exe or Localization/*_xml.pak."
                }
            }
        }

        if ($InstallScaleformMod -and ($SkipGameComponents -or -not $resolvedGameDir)) {
            throw 'Scaleform installation requires a game directory and game component installation.'
        }

        Save-CurrentInstallation

        # Refresh Steam when requested or when updating this installation's wrapper.
        $wrapperPath = Join-Path $resolvedDataDir 'steam_launch_wrapper.cmd'
        $wrapperOwnedByThisInstall = $false
        if (Test-Path -LiteralPath $wrapperPath) {
            $wTxt = Get-Content -LiteralPath $wrapperPath -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
            if ($wTxt -and $wTxt.ToLowerInvariant().Contains($normInstall + '\')) {
                $wrapperOwnedByThisInstall = $true
            }
        }
        if ($ConfigureSteam -or $wrapperOwnedByThisInstall) {
            $stArgs = @('--install-helper', '--steam-status', '--data-dir', $resolvedDataDir)
            if ($SteamPath) { $stArgs += @('--steam-path', $SteamPath) }
            $stRes = Invoke-KcdHelper -ExePath $exeDst -Arguments $stArgs
            $steamConfiguredBefore = $false
            $configuredIds = @()
            if ($stRes.ExitCode -eq 0 -and $stRes.StdOut) {
                $stObj = $stRes.StdOut | ConvertFrom-Json
                $steamConfiguredBefore = [bool]$stObj.configured
                if ($stObj.profiles) {
                    $configuredIds = @($stObj.profiles | Where-Object { $_.is_configured } | ForEach-Object { [string]$_.account_id })
                }
            }
            if ($ConfigureSteam -or $steamConfiguredBefore) {
                $scArgs = @('--install-helper', '--steam-configure', '--target', $exeDst, '--data-dir', $resolvedDataDir)
                if ($SteamPath) { $scArgs += @('--steam-path', $SteamPath) }
                if ($configuredIds.Count -gt 0) {
                    $scArgs += @('--profile-ids', ($configuredIds -join ','))
                }
                $scRes = Invoke-KcdHelper -ExePath $exeDst -Arguments $scArgs
                if ($scRes.StdOut) {
                    $scObj = $scRes.StdOut | ConvertFrom-Json
                    if (-not $scObj.ok) {
                        Write-Warning "Steam integration notice: $($scObj.reason)"
                    }
                    else {
                        Write-Host "Steam LaunchOptions updated: $($scObj.wrapper)"
                    }
                }
            }
        }
    }
    finally {
        $env:KCDLJ_DATA_DIR = $prevDataEnv
    }
}

Write-Host "[4/4] Создание ярлыков..."
$wsh = New-Object -ComObject WScript.Shell
$iconPath = Join-Path $InstallDir '_internal\desktop\assets\kcd2_journal.ico'
if (-not (Test-Path -LiteralPath $iconPath)) {
    $iconPath = Join-Path $InstallDir 'desktop\assets\kcd2_journal.ico'
}
$createdShortcuts = @()
if ($CreateDesktopShortcut -and $DesktopDir) {
    New-Item -ItemType Directory -Path $DesktopDir -Force | Out-Null
    $lnkPath = Join-Path $DesktopDir 'KCD2 Language Journal.lnk'
    $sc = $wsh.CreateShortcut($lnkPath)
    if ($useFrozenExe) {
        $sc.TargetPath = $exeDst
        $sc.Arguments = ''
    }
    else {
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
    }
    else {
        $sc.TargetPath = 'wscript.exe'
        $sc.Arguments = "`"$vbsPath`""
    }
    $sc.WorkingDirectory = $InstallDir
    $sc.Description = 'KCD2 Language Journal Desktop'
    if (Test-Path -LiteralPath $iconPath) { $sc.IconLocation = "$iconPath, 0" }
    $sc.Save()
    $createdShortcuts += $smPath
}

Save-CurrentInstallation -Shortcuts $createdShortcuts
Write-Host "Installed KCD2 Language Journal Desktop to: $InstallDir"

if ($PromptSteamIfRunning -and -not $NoPrompt) {
    $steamRunningNow = @(Get-Process -Name 'steam' -ErrorAction SilentlyContinue).Count -gt 0
    if (-not $steamRunningNow) {
        $launchSteamAns = (Read-Host "Запустить Steam сейчас? / Launch Steam now? [Y/n]").Trim()
        if ($launchSteamAns -notmatch '^[nNнН]') {
            $steamCands = @()
            if ($SteamPath) { $steamCands += (Join-Path $SteamPath 'steam.exe') }
            $steamCands += @(
                (Join-Path ${env:ProgramFiles(x86)} 'Steam\steam.exe'),
                (Join-Path $env:ProgramFiles 'Steam\steam.exe')
            )
            $steamExeCand = $steamCands | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
            if ($steamExeCand) {
                Start-Process -FilePath $steamExeCand
                Write-Host "Steam запущен / Steam launched: $steamExeCand"
            }
        }
    }
}
