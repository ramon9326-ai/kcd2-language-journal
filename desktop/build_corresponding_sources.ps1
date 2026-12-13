[CmdletBinding()]
param(
    [string]$OutputZip = ''
)
$ErrorActionPreference = 'Stop'

$desktopDir = $PSScriptRoot
. (Join-Path $desktopDir 'installer\maintenance.ps1')
$projectRoot = [IO.Path]::GetFullPath((Join-Path $desktopDir '..'))
$KcdSndfileHash = Get-KcdPinnedSndfileHash (Join-Path $projectRoot 'third_party\libsndfile\SHA256SUMS.txt')
$evidenceDir = Join-Path $desktopDir 'build_onedir\source_evidence'
$libsndfileDir = Join-Path $projectRoot 'third_party\libsndfile'
$shibokenDir = Join-Path $projectRoot 'third_party\shiboken'
$releaseRoot = Join-Path $desktopDir 'release'

if (-not $OutputZip) {
    $OutputZip = Join-Path $releaseRoot "KCD2_Language_Journal_$KcdReleaseVersion-sources.zip"
}

$stageDir = Join-Path $releaseRoot "KCD2_Language_Journal_$KcdReleaseVersion-sources"
if (Test-Path -LiteralPath $stageDir) { Remove-Item -LiteralPath $stageDir -Recurse -Force }
if (Test-Path -LiteralPath $OutputZip) { Remove-Item -LiteralPath $OutputZip -Force }
New-Item -ItemType Directory -Path $stageDir -Force | Out-Null

# 1. Upstream source archives (Qt Base 6.12.0, PySide/Shiboken 6.12.0, SoundFile 0.14.0)
$upstreamDir = Join-Path $stageDir 'upstream'
New-Item -ItemType Directory -Path $upstreamDir -Force | Out-Null
foreach ($name in @(
    'qtbase-everywhere-src-6.12.0.tar.xz',
    'pyside-setup-everywhere-src-6.12.0.tar.xz',
    'soundfile-0.14.0.tar.gz'
)) {
    $src = Join-Path $evidenceDir $name
    if (-not (Test-Path -LiteralPath $src)) { throw "Missing source archive: $src" }
    Copy-Item -LiteralPath $src -Destination $upstreamDir -Force
}

# 2. libsndfile + static codecs sources and build script
$sndDst = Join-Path $stageDir 'libsndfile'
New-Item -ItemType Directory -Path (Join-Path $sndDst 'sources') -Force | Out-Null
$sndTarballs = @(Get-ChildItem -LiteralPath (Join-Path $libsndfileDir 'sources') -Filter '*.tar.gz' -File)
if ($sndTarballs.Count -ne 5) {
    throw "Expected 5 libsndfile/codec source tarballs, found $($sndTarballs.Count)"
}
foreach ($tb in $sndTarballs) {
    Copy-Item -LiteralPath $tb.FullName -Destination (Join-Path $sndDst 'sources') -Force
}
Copy-Item -LiteralPath (Join-Path $libsndfileDir 'build_libsndfile.ps1') -Destination $sndDst -Force
Copy-Item -LiteralPath (Join-Path $libsndfileDir 'README.md') -Destination $sndDst -Force
$sourceSums = @(Get-Content -LiteralPath (Join-Path $libsndfileDir 'SHA256SUMS.txt') -Encoding UTF8 | Where-Object { $_ -match '^\s*[0-9a-fA-F]{64}\s+sources/' })
if ($sourceSums.Count -ne 5) { throw 'Expected exactly five source checksum entries.' }
[IO.File]::WriteAllText((Join-Path $sndDst 'SHA256SUMS.txt'), ($sourceSums -join "`n") + "`n", [Text.UTF8Encoding]::new($false))

# 3. Shiboken build docs and batch helper
$shibDst = Join-Path $stageDir 'shiboken'
New-Item -ItemType Directory -Path $shibDst -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $shibokenDir 'README.md') -Destination $shibDst -Force
Copy-Item -LiteralPath (Join-Path $shibokenDir 'build_shiboken_nmake.bat') -Destination $shibDst -Force

# 4. Top-level notices & guide
Copy-Item -LiteralPath (Join-Path $desktopDir 'release_docs\THIRD_PARTY_LICENSES.md') -Destination $stageDir -Force
Copy-Item -LiteralPath (Join-Path $desktopDir 'release_docs\licenses\CORRESPONDING_SOURCES.md') -Destination $stageDir -Force
Copy-Item -LiteralPath (Join-Path $desktopDir 'release_docs\licenses') -Destination (Join-Path $stageDir 'licenses') -Recurse -Force
foreach ($relative in @('THIRD_PARTY_LICENSES.md', 'CORRESPONDING_SOURCES.md', 'licenses\CORRESPONDING_SOURCES.md', 'licenses\SBOM.json')) {
    $path = Join-Path $stageDir $relative
    $content = [IO.File]::ReadAllText($path, [Text.Encoding]::UTF8)
    [IO.File]::WriteAllText($path, $content.Replace('{{KCDLJ_VERSION}}', $KcdReleaseVersion).Replace('{{LIBSNDFILE_SHA256}}', $KcdSndfileHash), [Text.UTF8Encoding]::new($false))
}

# 5. SHA256SUMS.txt
$sums = Get-ChildItem -LiteralPath $stageDir -Recurse -File | Sort-Object FullName | ForEach-Object {
    $rel = $_.FullName.Substring($stageDir.Length + 1).Replace('\', '/')
    $hash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $rel"
}
[IO.File]::WriteAllText((Join-Path $stageDir 'SHA256SUMS.txt'), ($sums -join "`r`n") + "`r`n", [Text.UTF8Encoding]::new($false))

Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($stageDir, $OutputZip, [IO.Compression.CompressionLevel]::Optimal, $true)
Write-Host "Created corresponding sources archive: $OutputZip ($((Get-Item -LiteralPath $OutputZip).Length) bytes)"
