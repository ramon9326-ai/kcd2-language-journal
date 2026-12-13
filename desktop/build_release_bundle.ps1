[CmdletBinding()]
param(
    [string]$PythonExe = 'python',
    [switch]$SkipBuild,
    [string]$BundleName = '',
    [string]$OutputDir = ''
)
$ErrorActionPreference = 'Stop'

$desktopDir = $PSScriptRoot
$projectRoot = [IO.Path]::GetFullPath((Join-Path $desktopDir '..'))
. (Join-Path $desktopDir 'installer\maintenance.ps1')
if (-not $BundleName) { $BundleName = "KCD2_Language_Journal_$KcdReleaseVersion-candidate" }
$KcdSndfileHash = Get-KcdPinnedSndfileHash (Join-Path $projectRoot 'third_party\libsndfile\SHA256SUMS.txt')

if (-not $SkipBuild) {
    & (Join-Path $desktopDir 'build_desktop_exe.ps1') -PythonExe $PythonExe -OneDir
}

$exeSrc = Join-Path $desktopDir 'dist_onedir\KCD2LanguageJournalDesktop\KCD2LanguageJournalDesktop.exe'
if (-not (Test-Path -LiteralPath $exeSrc)) {
    throw "Built EXE not found: $exeSrc"
}

$releaseRoot = if ($OutputDir) { $OutputDir } else { Join-Path $desktopDir 'release' }
New-Item -ItemType Directory -Path $releaseRoot -Force | Out-Null
$stageDir = Join-Path $releaseRoot $BundleName
$zipPath = Join-Path $releaseRoot ($BundleName + '.zip')

if (Test-Path -LiteralPath $stageDir) { Remove-Item -LiteralPath $stageDir -Recurse -Force }
if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
New-Item -ItemType Directory -Path $stageDir -Force | Out-Null

# 1. Standalone EXE & UI assets
Copy-Item -LiteralPath $exeSrc -Destination (Join-Path $stageDir 'KCD2LanguageJournalDesktop.exe') -Force
Copy-Item -LiteralPath (Join-Path (Split-Path -Parent $exeSrc) '_internal') -Destination $stageDir -Recurse
Copy-Item -LiteralPath (Join-Path $projectRoot 'docs\INDEPENDENT_TESTERS_RU_EN.md') -Destination $stageDir

# 2. Only OUR native ASI helpers (never third-party dinput8.dll or KCD2_SoundFramework.asi)
$compDst = Join-Path $stageDir 'game_components'
New-Item -ItemType Directory -Path $compDst -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $projectRoot 'native_sfw_flush\lj_sfw_flush.asi') -Destination (Join-Path $compDst 'lj_sfw_flush.asi') -Force
Copy-Item -LiteralPath (Join-Path $projectRoot 'tools\native_bridge\KCD2_JournalBridge.asi') -Destination (Join-Path $compDst 'KCD2_JournalBridge.asi') -Force

# 3. Installer / Uninstaller scripts + user-friendly BAT wrappers
Copy-Item -LiteralPath (Join-Path $desktopDir 'installer\install_desktop.ps1') -Destination (Join-Path $stageDir 'install_desktop.ps1') -Force
Copy-Item -LiteralPath (Join-Path $desktopDir 'installer\uninstall_desktop.ps1') -Destination (Join-Path $stageDir 'uninstall_desktop.ps1') -Force
Copy-Item -LiteralPath (Join-Path $desktopDir 'installer\maintenance.ps1') -Destination (Join-Path $stageDir 'maintenance.ps1') -Force

$installBat = @(
    '@echo off'
    'chcp 65001 >nul'
    'start "" "%~dp0KCD2LanguageJournalDesktop.exe" --installer-gui'
) -join "`r`n"
[IO.File]::WriteAllText((Join-Path $stageDir 'Install_KCD2_Language_Journal.bat'), ($installBat + "`r`n"), [Text.UTF8Encoding]::new($false))

$uninstallBat = @(
    '@echo off'
    'chcp 65001 >nul'
    'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall_desktop.ps1"'
    'pause'
) -join "`r`n"
[IO.File]::WriteAllText((Join-Path $stageDir 'Uninstall_KCD2_Language_Journal.bat'), ($uninstallBat + "`r`n"), [Text.UTF8Encoding]::new($false))

# Static UTF-8 Markdown avoids PowerShell interpolation of Markdown backticks.
foreach ($doc in @('README_BETA.md', 'THIRD_PARTY_LICENSES.md')) {
    $content = [IO.File]::ReadAllText((Join-Path $desktopDir "release_docs\$doc"), [Text.Encoding]::UTF8)
    [IO.File]::WriteAllText((Join-Path $stageDir $doc), $content.Replace('{{KCDLJ_VERSION}}', $KcdReleaseVersion).Replace('{{LIBSNDFILE_SHA256}}', $KcdSndfileHash), [Text.UTF8Encoding]::new($false))
}
Copy-Item -LiteralPath (Join-Path $desktopDir 'release_docs\licenses') -Destination $stageDir -Recurse
foreach ($name in @('CORRESPONDING_SOURCES.md', 'SBOM.json')) {
    $path = Join-Path (Join-Path $stageDir 'licenses') $name
    $content = [IO.File]::ReadAllText($path, [Text.Encoding]::UTF8)
    [IO.File]::WriteAllText($path, $content.Replace('{{KCDLJ_VERSION}}', $KcdReleaseVersion).Replace('{{LIBSNDFILE_SHA256}}', $KcdSndfileHash), [Text.UTF8Encoding]::new($false))
}
& $PythonExe (Join-Path $desktopDir 'record_release_inventory.py') $exeSrc (Join-Path $stageDir 'licenses')
if ($LASTEXITCODE -ne 0) { throw 'Executable composition or runtime notices could not be verified' }

# 5. Verify zero forbidden files in staged bundle
$forbidden = Get-ChildItem -LiteralPath $stageDir -Recurse -File | Where-Object {
    $_.Extension.ToLowerInvariant() -in @('.db', '.sqlite', '.sqlite3', '.jsonl', '.pak', '.ogg', '.obj', '.pyc', '.log', '.kcdlj') -or
    $_.Name -in @('dinput8.dll', 'KCD2_SoundFramework.asi', 'capture_first_enriched.jsonl')
}
if ($forbidden) {
    throw "Forbidden files found in release bundle: $($forbidden.FullName -join ', ')"
}

# 6. SHA256SUMS.txt & ZIP archive
$sums = Get-ChildItem -LiteralPath $stageDir -Recurse -File | Sort-Object FullName | ForEach-Object {
    $rel = $_.FullName.Substring($stageDir.Length + 1).Replace('\', '/')
    $hash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $rel"
}
[IO.File]::WriteAllText((Join-Path $stageDir 'SHA256SUMS.txt'), ($sums -join "`r`n") + "`r`n", [Text.UTF8Encoding]::new($false))

Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($stageDir, $zipPath, [IO.Compression.CompressionLevel]::Optimal, $true)
Write-Host "Staged release bundle: $stageDir"
Write-Host "Created release archive: $zipPath"
