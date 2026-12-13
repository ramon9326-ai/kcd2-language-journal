[CmdletBinding()]
param(
    [string]$PythonExe = 'python',
    [string]$BundleName = '',
    [string]$RealGameDir = '',
    [switch]$SkipPytest,
    [switch]$SkipVerify
)
$ErrorActionPreference = 'Stop'

$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
. (Join-Path $root 'desktop\installer\maintenance.ps1')
if (-not $BundleName) { $BundleName = "KCD2_Language_Journal_$KcdReleaseVersion" }
$releaseDir = Join-Path $root 'desktop\release'
$previousDir = Join-Path $releaseDir 'previous'
New-Item -ItemType Directory -Path $releaseDir -Force | Out-Null

$finalReportPath = Join-Path $releaseDir ($BundleName + '_REPORT.json')
$failedReportPath = Join-Path $releaseDir ($BundleName + '_REPORT.FAILED.json')
if (Test-Path -LiteralPath $failedReportPath) { Remove-Item -LiteralPath $failedReportPath -Force }

$stagingDir = Join-Path ([IO.Path]::GetTempPath()) ("kcdlj_release_stage_" + [Guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $stagingDir -Force | Out-Null

$report = [ordered]@{
    bundle_name = $BundleName
    status = 'FAILED'
    timestamp_utc = (Get-Date).ToUniversalTime().ToString('o')
    strict_isolation = $true
    pytest_passed = $false
    pytest_skipped = [bool]$SkipPytest
    release_zip = $null
    release_zip_sha256 = $null
    sources_zip = $null
    sources_zip_sha256 = $null
    verify_public_beta_ok = $false
    verify_skipped = [bool]$SkipVerify
    error = $null
}

try {
    # Step 1: Strict test isolation + pytest (split isolated vs read-only game PAK)
    if (-not $SkipPytest) {
        Write-Host "=== Step 1: Running isolated pytest and read-only PAK tests ==="
        $isoRoot = Join-Path $stagingDir 'pytest_iso'
        $isoData = Join-Path $isoRoot 'data'
        $isoGame = Join-Path $isoRoot 'game'
        New-Item -ItemType Directory -Path $isoData, (Join-Path $isoGame 'Localization') -Force | Out-Null

        $resolvedRealGame = $RealGameDir
        if (-not $resolvedRealGame -and $env:KCD2_GAME_DIR) {
            $resolvedRealGame = $env:KCD2_GAME_DIR
        }
        if (-not $resolvedRealGame) {
            $toolsDirPy = (Join-Path $root 'tools').Replace('\', '\\')
            $resolvedRealGame = (& $PythonExe -X utf8 -c "import sys; sys.path.insert(0, r'$toolsDirPy'); from profile_db import locate_kcd2_game_dir; p = locate_kcd2_game_dir(); print(p if p else '')" 2>$null | Select-Object -Last 1).Trim()
        }
        $getGameSnap = {
            param([string]$gDir)
            if (-not $gDir -or -not (Test-Path -LiteralPath $gDir)) { return @() }
            $res = @()
            foreach ($sub in @('Bin\Win64MasterMasterSteamPGO', 'Data\Scripts', 'Mods')) {
                $p = Join-Path $gDir $sub
                if (Test-Path -LiteralPath $p) {
                    $res += Get-ChildItem -LiteralPath $p -Recurse -File -ErrorAction SilentlyContinue | ForEach-Object {
                        "$($_.FullName)|$($_.Length)|$($_.LastWriteTimeUtc.Ticks)"
                    }
                }
            }
            return ($res | Sort-Object)
        }
        $beforeSnap = (& $getGameSnap $resolvedRealGame) -join "`n"

        $savedEnv = @{
            KCDLJ_DATA_DIR = $env:KCDLJ_DATA_DIR
            KCD2_GAME_DIR = $env:KCD2_GAME_DIR
            KCDLJ_STRICT_TEST_ISOLATION = $env:KCDLJ_STRICT_TEST_ISOLATION
        }
        try {
            $env:KCDLJ_DATA_DIR = $isoData
            $env:KCD2_GAME_DIR = $isoGame
            $env:KCDLJ_STRICT_TEST_ISOLATION = '1'
            & $PythonExe -X utf8 -m pytest -q -m "not real_game_pak_ro" -o faulthandler_timeout=35 --basetemp (Join-Path $stagingDir 'pytest_tmp_iso')
            if ($LASTEXITCODE -ne 0) { throw "Isolated pytest failed with exit code $LASTEXITCODE" }

            if ($resolvedRealGame -and (Test-Path -LiteralPath (Join-Path $resolvedRealGame 'Localization'))) {
                $env:KCD2_GAME_DIR = $resolvedRealGame
                & $PythonExe -X utf8 -m pytest -q -m "real_game_pak_ro" -o faulthandler_timeout=35 --basetemp (Join-Path $stagingDir 'pytest_tmp_ro')
                if ($LASTEXITCODE -ne 0) { throw "Read-only PAK pytest failed with exit code $LASTEXITCODE" }
            } else {
                Write-Host "Skipping real_game_pak_ro tests: no explicit KCD2 game directory found."
            }
            $report.pytest_passed = $true
        } finally {
            foreach ($k in $savedEnv.Keys) {
                if ($null -eq $savedEnv[$k]) { Remove-Item "Env:$k" -ErrorAction SilentlyContinue }
                else { Set-Item "Env:$k" $savedEnv[$k] }
            }
        }
        $afterSnap = (& $getGameSnap $resolvedRealGame) -join "`n"
        if ($beforeSnap -ne $afterSnap) {
            throw "Real game directory changed during automated pytest run!"
        }
    }

    # Step 2: Build onedir + stage release bundle in temporary stagingDir
    Write-Host "=== Step 2: Building onedir and staging release bundle ==="
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'desktop\build_release_bundle.ps1') -PythonExe $PythonExe -BundleName $BundleName -OutputDir $stagingDir
    if ($LASTEXITCODE -ne 0) { throw "build_release_bundle.ps1 failed with exit code $LASTEXITCODE" }

    $stagedZip = Join-Path $stagingDir ($BundleName + '.zip')
    $stagedFolder = Join-Path $stagingDir $BundleName
    $report.release_zip_sha256 = (Get-FileHash -LiteralPath $stagedZip -Algorithm SHA256).Hash.ToLowerInvariant()

    # Step 3: Build corresponding sources archive in temporary stagingDir
    Write-Host "=== Step 3: Building corresponding sources archive ==="
    $stagedSourcesZip = Join-Path $stagingDir ($BundleName + '-sources.zip')
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'desktop\build_corresponding_sources.ps1') -OutputZip $stagedSourcesZip
    if ($LASTEXITCODE -ne 0) { throw "build_corresponding_sources.ps1 failed with exit code $LASTEXITCODE" }

    $report.sources_zip_sha256 = (Get-FileHash -LiteralPath $stagedSourcesZip -Algorithm SHA256).Hash.ToLowerInvariant()

    # Check the actual staged archives, including bundled ZIP and source tarballs,
    # for the builder's user profile and the private paths used in this run.
    $privatePaths = @('--private-path', $root)
    if ($resolvedRealGame) { $privatePaths += @('--private-path', $resolvedRealGame) }
    elseif ($RealGameDir) { $privatePaths += @('--private-path', $RealGameDir) }
    foreach ($archive in @($stagedZip, $stagedSourcesZip)) {
        & $PythonExe -X utf8 (Join-Path $root 'scripts\check_release_privacy.py') $archive @privatePaths
        if ($LASTEXITCODE -ne 0) { throw "Private local path found in staged archive: $archive" }
    }
    & $PythonExe -X utf8 (Join-Path $root 'scripts\check_corresponding_sources.py') $stagedZip $stagedSourcesZip
    if ($LASTEXITCODE -ne 0) { throw 'The distributed source archive does not match the application archive.' }

    # Step 4: Verify staged ZIP
    if (-not $SkipVerify) {
        Write-Host "=== Step 4: Running verify_public_beta.ps1 on staged ZIP ==="
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'scripts\verify_public_beta.ps1') -ZipPath $stagedZip -PythonExe $PythonExe
        if ($LASTEXITCODE -ne 0) { throw "verify_public_beta.ps1 failed with exit code $LASTEXITCODE" }
        $report.verify_public_beta_ok = $true
    }

    # Step 5: Preserve previous verified release before publishing
    $finalZip = Join-Path $releaseDir ($BundleName + '.zip')
    $finalFolder = Join-Path $releaseDir $BundleName
    $finalSourcesZip = Join-Path $releaseDir ($BundleName + '-sources.zip')

    if (Test-Path -LiteralPath $finalReportPath) {
        try {
            $prevObj = Get-Content -LiteralPath $finalReportPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($prevObj.status -eq 'VERIFIED' -and (Test-Path -LiteralPath $finalZip)) {
                New-Item -ItemType Directory -Path $previousDir -Force | Out-Null
                Copy-Item -LiteralPath $finalZip -Destination (Join-Path $previousDir ($BundleName + '.zip')) -Force
                if (Test-Path -LiteralPath $finalSourcesZip) {
                    Copy-Item -LiteralPath $finalSourcesZip -Destination (Join-Path $previousDir ($BundleName + '-sources.zip')) -Force
                }
                Copy-Item -LiteralPath $finalReportPath -Destination (Join-Path $previousDir ($BundleName + '_REPORT.json')) -Force
                Write-Host "Preserved previous verified release in $previousDir"
            }
        } catch {
            Write-Warning "Could not archive previous report: $($_.Exception.Message)"
        }
    }

    # Publish verified ZIPs independently of any external lock on the unpacked release folder
    if (Test-Path -LiteralPath $finalZip) { Remove-Item -LiteralPath $finalZip -Force }
    if (Test-Path -LiteralPath $finalSourcesZip) { Remove-Item -LiteralPath $finalSourcesZip -Force }

    Copy-Item -LiteralPath $stagedZip -Destination $finalZip -Force
    Copy-Item -LiteralPath $stagedSourcesZip -Destination $finalSourcesZip -Force

    try {
        if (Test-Path -LiteralPath $finalFolder) { Remove-Item -LiteralPath $finalFolder -Recurse -Force -ErrorAction Stop }
        Copy-Item -LiteralPath $stagedFolder -Destination $finalFolder -Recurse -Force -ErrorAction Stop
    } catch {
        Write-Warning "Skipped updating unpacked release folder '$finalFolder' (in use by another process): $($_.Exception.Message)"
    }

    $report.release_zip = $finalZip
    $report.sources_zip = $finalSourcesZip
    $report.status = if (-not $SkipPytest -and -not $SkipVerify) { 'VERIFIED' } else { 'PARTIAL' }

    $staleReportPath = Join-Path $releaseDir ($BundleName + '_REPORT.STALE.json')
    if (Test-Path -LiteralPath $staleReportPath) { Remove-Item -LiteralPath $staleReportPath -Force }
    $json = $report | ConvertTo-Json -Depth 4
    [IO.File]::WriteAllText($finalReportPath, $json + "`r`n", [Text.UTF8Encoding]::new($false))
    Write-Host "Release preparation complete ($($report.status)). Report: $finalReportPath"
    Write-Host $json
} catch {
    $report.status = 'FAILED'
    $report.error = $_.Exception.Message
    if (Test-Path -LiteralPath $finalReportPath) {
        Move-Item -LiteralPath $finalReportPath -Destination (Join-Path $releaseDir ($BundleName + '_REPORT.STALE.json')) -Force
    }
    [IO.File]::WriteAllText($failedReportPath, ($report | ConvertTo-Json -Depth 4) + "`r`n", [Text.UTF8Encoding]::new($false))
    throw
} finally {
    if (Test-Path -LiteralPath $stagingDir) {
        Remove-Item -LiteralPath $stagingDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
