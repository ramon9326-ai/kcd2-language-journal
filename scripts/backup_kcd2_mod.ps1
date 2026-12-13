[CmdletBinding()]
param(
    [string]$BackupDir = '',
    [switch]$SkipDepsArchive
)

$ErrorActionPreference = 'Stop'
if (-not $BackupDir) {
    $projectsFolder = [string]::Concat([char]0x041F, [char]0x0440, [char]0x043E, [char]0x0435, [char]0x043A, [char]0x0442, [char]0x044B)
    $BackupDir = Join-Path 'P:\Other\Backups' "$projectsFolder\KCD2 mod"
}
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$files = [Collections.Generic.List[System.IO.FileInfo]]::new()
Get-ChildItem -LiteralPath $root -File | Where-Object {
    $_.Extension.ToLowerInvariant() -in @('.md', '.bat', '.vbs', '.ini', '.toml', '.json', '.yaml', '.yml', '.txt', '.cfg') -or $_.Name -eq '.gitignore'
} | ForEach-Object { $files.Add($_) }

# Lightweight source code, docs, tests, locales, native_launcher, logs, storage, third_party scripts/notices, and analysis.
# Heavy third_party binaries/archives and upstream source_evidence are stored in the companion kcd2_mod_deps_*.zip archive.
$includeDirs = @('docs', 'tools', 'tests', 'experiments', 'locales', 'native_launcher', 'native_sfw_flush', 'desktop', 'logs', 'storage', 'scripts', 'analysis', 'third_party')
foreach ($dirName in $includeDirs) {
    $dirPath = Join-Path $root $dirName
    if (Test-Path -LiteralPath $dirPath -PathType Container) {
        Get-ChildItem -LiteralPath $dirPath -Recurse -File -Force | Where-Object {
            $rel = $_.FullName.Substring($root.Length)
            $isOurAsi = ($rel -match '\\native_sfw_flush\\lj_sfw_flush\.asi$' -or $rel -match '\\tools\\native_bridge\\KCD2_JournalBridge\.asi$')
            -not ($rel -match '\\(__pycache__|\.git|local_voice_cache|xml_index_cache|tmp|build|dist|target|WHGameTargeted\.rep|WHGameTrace\.rep|bridge_test_[0-9a-f]+)\\') -and
            -not ($rel -match '^\\desktop\\(build_onedir|dist_onedir|release)\\') -and
            -not ($rel -match '^\\logs\\(nexus-version-test|sbom-validation)\\') -and
            -not ($rel -match '^\\logs\\.*\\(_internal|Extracted ZIP|BrokenBundle|pytest-of-[^\\]+)\\') -and
            -not ($rel -match '^\\logs\\(crash-matrix-|crash-custom-lgpl-|sndfile-update-|lgpl-update-|notices-test-|qt-user-update-|onefile-crash-|shiboken-|ogg-worker-|migration-|KCD2LJ_BetaVerify_|release-baseline-|pytest_|onedir_pytest|beta_final_|beta_release_gate|release_gate_pytest)') -and
            -not ($rel -match '\.rep\\') -and
            ($isOurAsi -or $_.Extension.ToLowerInvariant() -notin @('.pyc', '.pyo', '.tmp', '.dll', '.pyd', '.asi', '.exe', '.zip', '.7z', '.tar', '.gz', '.xz', '.pdb', '.exp', '.lib'))
        } | ForEach-Object { $files.Add($_) }
    }
}

if ($files.Count -eq 0) {
    throw 'No KCD2 mod project files found.'
}

if (-not (Test-Path -LiteralPath ([IO.Path]::GetPathRoot($BackupDir)))) {
    throw "Cloud backup drive unavailable: $BackupDir"
}

New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss_fff'
$zipName = "kcd2_mod_backup_${stamp}.zip"
$destination = Join-Path $BackupDir $zipName
$temporary = $destination + '.partial'
$stream = $null
$zip = $null

try {
    $stream = [IO.File]::Open($temporary, [IO.FileMode]::CreateNew)
    $zip = [IO.Compression.ZipArchive]::new($stream, [IO.Compression.ZipArchiveMode]::Create)
    foreach ($file in $files) {
        $relative = $file.FullName.Substring($root.TrimEnd('\').Length + 1).Replace('\', '/')
        if ($relative -match '^storage/(supervisor\.log|supervisor\.pid)$') { continue }
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $file.FullName, $relative, [IO.Compression.CompressionLevel]::Optimal) | Out-Null
    }
    $zip.Dispose(); $zip = $null
    $stream.Dispose(); $stream = $null
    Move-Item -LiteralPath $temporary -Destination $destination
    $sizeMb = [Math]::Round((Get-Item -LiteralPath $destination).Length / 1MB, 2)
    Write-Host "Backup created: $destination"
    Write-Host "Files archived: $($files.Count) ($sizeMb MB)"
} catch {
    if ($zip) { $zip.Dispose() }
    if ($stream) { $stream.Dispose() }
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
    throw
}

if (-not $SkipDepsArchive) {
    $depsFiles = [Collections.Generic.List[string]]::new()
    $tpBin = Join-Path $root 'third_party\libsndfile\bin\libsndfile_x64.dll'
    if (Test-Path -LiteralPath $tpBin) { $depsFiles.Add($tpBin) }
    $tpSources = Join-Path $root 'third_party\libsndfile\sources'
    if (Test-Path -LiteralPath $tpSources) {
        Get-ChildItem -LiteralPath $tpSources -Filter '*.tar.gz' -File | ForEach-Object { $depsFiles.Add($_.FullName) }
    }
    $evDir = Join-Path $root 'desktop\build_onedir\source_evidence'
    foreach ($name in @('qtbase-everywhere-src-6.12.0.tar.xz', 'pyside-setup-everywhere-src-6.12.0.tar.xz', 'soundfile-0.14.0.tar.gz')) {
        $evFile = Join-Path $evDir $name
        if (Test-Path -LiteralPath $evFile) { $depsFiles.Add($evFile) }
    }
    if ($depsFiles.Count -gt 0) {
        $depsZipName = "kcd2_mod_deps_${stamp}.zip"
        $depsDest = Join-Path $BackupDir $depsZipName
        $depsTemp = $depsDest + '.partial'
        $dStream = $null
        $dZip = $null
        try {
            $dStream = [IO.File]::Open($depsTemp, [IO.FileMode]::CreateNew)
            $dZip = [IO.Compression.ZipArchive]::new($dStream, [IO.Compression.ZipArchiveMode]::Create)
            foreach ($df in $depsFiles) {
                $rel = $df.Substring($root.TrimEnd('\').Length + 1).Replace('\', '/')
                [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($dZip, $df, $rel, [IO.Compression.CompressionLevel]::Optimal) | Out-Null
            }
            $dZip.Dispose(); $dZip = $null
            $dStream.Dispose(); $dStream = $null
            Move-Item -LiteralPath $depsTemp -Destination $depsDest
            $dSizeMb = [Math]::Round((Get-Item -LiteralPath $depsDest).Length / 1MB, 2)
            Write-Host "Dependencies backup created: $depsDest ($($depsFiles.Count) files, $dSizeMb MB)"
        } catch {
            if ($dZip) { $dZip.Dispose() }
            if ($dStream) { $dStream.Dispose() }
            if (Test-Path -LiteralPath $depsTemp) { Remove-Item -LiteralPath $depsTemp -Force }
            throw
        }
    }
}
