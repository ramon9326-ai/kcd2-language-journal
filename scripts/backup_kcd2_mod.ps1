[CmdletBinding()]
param([string]$BackupDir = 'P:\Other\Backups\Проекты\KCD2 mod')

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$files = [Collections.Generic.List[System.IO.FileInfo]]::new()
Get-ChildItem -LiteralPath $root -File | Where-Object {
    $_.Extension.ToLowerInvariant() -in @('.md', '.bat', '.vbs') -or $_.Name -eq '.gitignore'
} | ForEach-Object { $files.Add($_) }

# Only lightweight source code, docs, tests, locales, native_launcher, logs, storage, and text analysis reports.
# Excludes Ghidra binary repositories (*.rep), downloaded archives/DLLs, local_voice_cache, and build caches.
$includeDirs = @('docs', 'tools', 'tests', 'experiments', 'locales', 'native_launcher', 'native_sfw_flush', 'desktop', 'logs', 'storage', 'scripts', 'analysis')
foreach ($dirName in $includeDirs) {
    $dirPath = Join-Path $root $dirName
    if (Test-Path -LiteralPath $dirPath -PathType Container) {
        Get-ChildItem -LiteralPath $dirPath -Recurse -File -Force | Where-Object {
            $rel = $_.FullName.Substring($root.Length)
            $isOurAsi = ($rel -match '\\native_sfw_flush\\lj_sfw_flush\.asi$')
            -not ($rel -match '\\(__pycache__|\.git|local_voice_cache|tmp|build|dist|target|WHGameTargeted\.rep|WHGameTrace\.rep|bridge_test_[0-9a-f]+)\\') -and
            -not ($rel -match '\.rep\\') -and
            ($isOurAsi -or $_.Extension.ToLowerInvariant() -notin @('.pyc', '.pyo', '.tmp', '.dll', '.asi', '.exe', '.zip', '.7z', '.pdb', '.exp', '.lib'))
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
$zipName = 'kcd2_mod_backup_' + (Get-Date -Format 'yyyyMMdd_HHmmss_fff') + '.zip'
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
