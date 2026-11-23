[CmdletBinding()]
param(
    [string]$PythonExe = 'python'
)
$ErrorActionPreference = 'Stop'
$desktopDir = $PSScriptRoot
$projectRoot = [IO.Path]::GetFullPath((Join-Path $desktopDir '..'))

& $PythonExe -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller is not installed. Run: $PythonExe -m pip install pyinstaller"
}

$distDir = Join-Path $desktopDir 'dist'
$workDir = Join-Path $desktopDir 'build'
$iconPath = Join-Path $desktopDir 'assets\kcd2_journal.ico'

$args = @(
    '-m', 'PyInstaller',
    '--noconfirm',
    '--clean',
    '--windowed',
    '--onefile',
    '--name', 'KCD2LanguageJournalDesktop',
    '--distpath', $distDir,
    '--workpath', $workDir,
    '--specpath', $workDir,
    '--paths', (Join-Path $projectRoot 'tools'),
    '--paths', (Join-Path $projectRoot 'experiments\04-player-controls'),
    '--add-data', "$(Join-Path $projectRoot 'tools');tools",
    '--add-data', "$(Join-Path $projectRoot 'locales');locales",
    '--add-data', "$(Join-Path $projectRoot 'experiments\04-player-controls\audio_worker.py');experiments/04-player-controls",
    '--add-data', "$(Join-Path $projectRoot 'experiments\04-player-controls\audio_probe.py');experiments/04-player-controls",
    '--add-data', "$(Join-Path $desktopDir 'assets');desktop/assets",
    '--hidden-import', 'audio_worker',
    '--hidden-import', 'audio_probe',
    '--hidden-import', 'journal_store',
    '--hidden-import', 'profile_db',
    '--hidden-import', 'steam_launch',
    '--hidden-import', 'soundfile',
    '--hidden-import', 'numpy'
)
if (Test-Path -LiteralPath $iconPath) {
    $args += @('--icon', $iconPath)
}
$args += (Join-Path $desktopDir 'app.py')

& $PythonExe @args
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed with exit code $LASTEXITCODE"
}
Write-Host "Built standalone Desktop EXE: $(Join-Path $distDir 'KCD2LanguageJournalDesktop.exe')"
