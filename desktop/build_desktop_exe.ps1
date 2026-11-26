[CmdletBinding()]
param(
    [string]$PythonExe = 'python',
    [switch]$OneDir
)
$ErrorActionPreference = 'Stop'
$desktopDir = $PSScriptRoot
$projectRoot = [IO.Path]::GetFullPath((Join-Path $desktopDir '..'))

& $PythonExe -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller is not installed. Run: $PythonExe -m pip install pyinstaller"
}

$distDir = Join-Path $desktopDir $(if ($OneDir) { 'dist_onedir' } else { 'dist' })
$workDir = Join-Path $desktopDir $(if ($OneDir) { 'build_onedir' } else { 'build' })
New-Item -ItemType Directory -Path $workDir -Force | Out-Null

# Stage clean Python tools & game_components without dev .obj, caches, or research logs.
$stageTools = Join-Path $workDir 'stage_tools'
$stageComponents = Join-Path $workDir 'stage_game_components'
foreach ($d in @($stageTools, $stageComponents)) {
    if (Test-Path -LiteralPath $d) { Remove-Item -LiteralPath $d -Recurse -Force }
    New-Item -ItemType Directory -Path $d -Force | Out-Null
}
Get-ChildItem -LiteralPath (Join-Path $projectRoot 'tools') -Filter '*.py' -File | Copy-Item -Destination $stageTools -Force
foreach ($comp in @(
    (Join-Path $projectRoot 'native_sfw_flush\lj_sfw_flush.asi'),
    (Join-Path $projectRoot 'tools\native_bridge\KCD2_JournalBridge.asi')
)) {
    if (Test-Path -LiteralPath $comp) {
        Copy-Item -LiteralPath $comp -Destination $stageComponents -Force
    }
}

$args = @(
    '-m', 'PyInstaller',
    '--noconfirm',
    '--clean',
    '--windowed',
    $(if ($OneDir) { '--onedir' } else { '--onefile' }),
    '--name', 'KCD2LanguageJournalDesktop',
    '--icon', (Join-Path $desktopDir 'assets\kcd2_journal.ico'),
    '--distpath', $distDir,
    '--workpath', $workDir,
    '--specpath', $workDir,
    '--paths', $desktopDir,
    '--paths', (Join-Path $projectRoot 'tools'),
    '--paths', (Join-Path $projectRoot 'experiments\04-player-controls'),
    '--paths', (Join-Path $projectRoot 'experiments\05-game-bridge'),
    '--add-data', "${stageTools};tools",
    '--add-data', "${stageComponents};game_components",
    '--add-data', "$(Join-Path $desktopDir 'assets');desktop/assets",
    '--add-data', "$(Join-Path $projectRoot 'locales');locales",
    '--add-data', "$(Join-Path $projectRoot 'experiments\04-player-controls\audio_worker.py');experiments/04-player-controls",
    '--add-data', "$(Join-Path $projectRoot 'experiments\04-player-controls\audio_probe.py');experiments/04-player-controls",
    '--add-data', "$(Join-Path $projectRoot 'experiments\05-game-bridge\log_bridge.py');experiments/05-game-bridge",
    '--hidden-import', 'audio_worker',
    '--hidden-import', 'audio_probe',
    '--hidden-import', 'i18n',
    '--hidden-import', 'overlay_controller',
    '--hidden-import', 'log_bridge',
    '--hidden-import', 'journal_store',
    '--hidden-import', 'journal_supervisor',
    '--hidden-import', 'conversation_grouping',
    '--hidden-import', 'voice_packs',
    '--hidden-import', 'profile_db',
    '--hidden-import', 'steam_launch',
    '--hidden-import', 'install_diagnostics',
    '--hidden-import', 'export_diagnostics',
    '--hidden-import', 'soundfile',
    '--hidden-import', 'numpy'
)
$args += (Join-Path $desktopDir 'app.py')

# Generate a spec and omit unused Qt plugins and their private runtime dependencies.
$spec = Join-Path $workDir 'KCD2LanguageJournalDesktop.spec'
$specArgs = @('-m', 'PyInstaller.utils.cliutils.makespec')
for ($i = 2; $i -lt $args.Count; $i++) {
    if ($args[$i] -in @('--noconfirm', '--clean')) { continue }
    if ($args[$i] -in @('--distpath', '--workpath')) { $i++; continue }
    $specArgs += $args[$i]
}
& $PythonExe @specArgs
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $spec)) { throw 'Could not generate PyInstaller spec' }
$specText = [IO.File]::ReadAllText($spec)
$qtFilter = @'
from pathlib import PureWindowsPath

qt_plugins = {"qwindows.dll", "qoffscreen.dll", "qminimal.dll", "qmodernwindowsstyle.dll"}
qt_libraries = {"qt6core.dll", "qt6gui.dll", "qt6network.dll", "qt6widgets.dll"}
def keep_binary(entry):
    path = PureWindowsPath(entry[0])
    name = path.name.lower()
    if path.parts[0].lower() != "pyside6":
        return name not in {"libcrypto-3-x64.dll", "libssl-3-x64.dll"}
    if "plugins" in path.parts:
        return name in qt_plugins
    if name.startswith("qt6"):
        return name in qt_libraries
    return name != "opengl32sw.dll"

a.binaries = [entry for entry in a.binaries if keep_binary(entry)]
pyz = PYZ(a.pure)
'@
if (-not $specText.Contains('pyz = PYZ(a.pure)')) { throw 'PyInstaller spec layout changed' }
[IO.File]::WriteAllText($spec, $specText.Replace('pyz = PYZ(a.pure)', $qtFilter), [Text.UTF8Encoding]::new($false))

& $PythonExe -m PyInstaller --noconfirm --clean --distpath $distDir --workpath $workDir $spec
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed with exit code $LASTEXITCODE"
}
$outputExe = if ($OneDir) {
    Join-Path $distDir 'KCD2LanguageJournalDesktop\KCD2LanguageJournalDesktop.exe'
} else {
    Join-Path $distDir 'KCD2LanguageJournalDesktop.exe'
}

if ($OneDir) {
    $customSndfile = Join-Path $projectRoot 'third_party\libsndfile\bin\libsndfile_x64.dll'
    $expectedSndfileSha = 'c9d7690d959db1e626bbf2fd4db8d2a7a5259b414d14891c74ebee7dbfa9fe29'
    if (-not (Test-Path -LiteralPath $customSndfile)) {
        throw "Custom libsndfile not found: $customSndfile"
    }
    $srcSndfileSha = (Get-FileHash -LiteralPath $customSndfile -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($srcSndfileSha -ne $expectedSndfileSha) {
        throw "Custom libsndfile SHA-256 mismatch: expected $expectedSndfileSha, got $srcSndfileSha"
    }
    $bundledDir = Split-Path -Parent $outputExe
    $targetSndfile = Join-Path $bundledDir '_internal\_soundfile_data\libsndfile_x64.dll'
    if (-not (Test-Path -LiteralPath $targetSndfile)) {
        throw "Expected PyInstaller _soundfile_data DLL not found: $targetSndfile"
    }
    Copy-Item -LiteralPath $customSndfile -Destination $targetSndfile -Force
    $dstSndfileSha = (Get-FileHash -LiteralPath $targetSndfile -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($dstSndfileSha -ne $expectedSndfileSha) {
        throw "Bundled libsndfile SHA-256 verification failed: expected $expectedSndfileSha, got $dstSndfileSha"
    }
    $otherSndfiles = @(Get-ChildItem -LiteralPath $bundledDir -Recurse -File -Filter '*sndfile*.dll' | Where-Object { $_.FullName -ne $targetSndfile })
    if ($otherSndfiles.Count -gt 0) {
        throw "Unexpected extra libsndfile DLL(s) in onedir: $($otherSndfiles.FullName -join ', ')"
    }
    Write-Host "Verified custom libsndfile_x64.dll SHA-256: $dstSndfileSha"
}
Write-Host "Built standalone Desktop EXE: $outputExe"
