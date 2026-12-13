# Single release version used by the installer and release builders.
$KcdReleaseVersion = '0.9.4-beta'

function Get-KcdPinnedSndfileHash {
    param([Parameter(Mandatory=$true)][string]$ChecksumFile)
    $lines = @(Get-Content -LiteralPath $ChecksumFile -Encoding UTF8 | Where-Object { $_ -match '^\s*[0-9a-fA-F]{64}\s+bin/libsndfile_x64\.dll\s*$' })
    if ($lines.Count -ne 1) { throw 'Expected one pinned libsndfile DLL checksum.' }
    return (($lines[0].Trim() -split '\s+')[0]).ToLowerInvariant()
}

function Invoke-KcdHelper {
    param(
        [Alias('Exe')]
        [string]$ExePath,
        [string[]]$Arguments,
        [string]$InputText = ''
    )
    $quoted = foreach ($a in $Arguments) {
        if ($a -match '[\s"]') { '"' + ($a -replace '"', '\"') + '"' } else { $a }
    }
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $ExePath
    $psi.Arguments = ($quoted -join ' ')
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.RedirectStandardInput = $true
    $psi.StandardOutputEncoding = [Text.UTF8Encoding]::new($false)
    $psi.StandardErrorEncoding = [Text.UTF8Encoding]::new($false)
    $proc = [System.Diagnostics.Process]::Start($psi)
    if ($InputText) {
        $bytes = [Text.UTF8Encoding]::new($false).GetBytes($InputText)
        $proc.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
        $proc.StandardInput.BaseStream.Flush()
        $proc.StandardInput.BaseStream.Close()
    } else {
        $proc.StandardInput.Close()
    }
    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit(120000)) {
        $proc.Kill()
        $proc.WaitForExit()
        throw "Installation helper timed out: $ExePath"
    }
    $stdOut = $stdoutTask.GetAwaiter().GetResult()
    $stdErr = $stderrTask.GetAwaiter().GetResult()
    return @{ ExitCode = $proc.ExitCode; StdOut = $stdOut; StdErr = $stdErr }
}

function Stop-KcdJournalForMaintenance {
    param([string]$ExePath, [string]$DataDir, [string]$Version)

    $running = @(Get-CimInstance Win32_Process -Filter "Name='KCD2LanguageJournalDesktop.exe'" |
        Where-Object { $_.ExecutablePath -eq $ExePath })
    if (-not $running.Count) { return }
    if ($Version -notmatch '^0\.9\.[1-9][0-9]*(?:-beta)?$') {
        throw 'Close the previous version of Language Journal and stop its Supervisor before continuing.'
    }

    $priorData = $env:KCDLJ_DATA_DIR
    try {
        $env:KCDLJ_DATA_DIR = $DataDir
        $exitRequest = Start-Process -FilePath $ExePath -ArgumentList '--exit-desktop' -PassThru -WindowStyle Hidden
        if (-not $exitRequest.WaitForExit(20000) -or $exitRequest.ExitCode -ne 0) {
            throw 'Language Journal did not respond to the Desktop shutdown request.'
        }
    } finally {
        $env:KCDLJ_DATA_DIR = $priorData
    }

    $metaPath = Join-Path $DataDir 'supervisor.meta.json'
    if (Test-Path -LiteralPath $metaPath) {
        $meta = Get-Content -LiteralPath $metaPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $supervisor = $running | Where-Object {
            $_.ProcessId -eq $meta.pid -and $_.CommandLine -match '(?:\s|^)--supervisor(?:\s|$)'
        } | Select-Object -First 1
        if ($supervisor -and $meta.exe -eq $ExePath -and $meta.data_dir -eq $DataDir) {
            $actual = Get-Process -Id $supervisor.ProcessId -ErrorAction SilentlyContinue
            if ($actual -and $actual.StartTime.ToFileTimeUtc() -eq [long]$meta.create_time_100ns) {
                [IO.File]::WriteAllText((Join-Path $DataDir "supervisor.stop.$($meta.pid)"), '')
            }
        }
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    do {
        $remaining = @(Get-CimInstance Win32_Process -Filter "Name='KCD2LanguageJournalDesktop.exe'" |
            Where-Object { $_.ExecutablePath -eq $ExePath })
        if (-not $remaining.Count) { return }
        foreach ($remSup in @($remaining | Where-Object { $_.CommandLine -match '(?:\s|^)--supervisor(?:\s|$)' })) {
            [IO.File]::WriteAllText((Join-Path $DataDir "supervisor.stop.$($remSup.ProcessId)"), '')
        }
        Start-Sleep -Milliseconds 300
    } while ([DateTime]::UtcNow -lt $deadline)

    $remaining = @(Get-CimInstance Win32_Process -Filter "Name='KCD2LanguageJournalDesktop.exe'" |
        Where-Object { $_.ExecutablePath -eq $ExePath })
    foreach ($rem in $remaining) {
        Stop-Process -Id $rem.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 500
    $left = @(Get-CimInstance Win32_Process -Filter "Name='KCD2LanguageJournalDesktop.exe'" |
        Where-Object { $_.ExecutablePath -eq $ExePath })
    if ($left.Count) {
        throw 'Language Journal processes are still running. Close the application before retrying.'
    }
}

function Assert-KcdDisjointDirectories {
    param([string]$InstallDir, [string]$DataDir, [string]$GameDir = '')
    foreach ($protected in @($DataDir, $GameDir)) {
        if (-not $protected) { continue }
        $a = $InstallDir.TrimEnd('\') + '\'
        $b = $protected.TrimEnd('\') + '\'
        if ($a.StartsWith($b, [StringComparison]::OrdinalIgnoreCase) -or
            $b.StartsWith($a, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'The application, user data, and game must be in separate directories.'
        }
    }
}

function Assert-KcdUnlinkedPath {
    param([string]$Path)
    $cursor = [IO.Path]::GetFullPath($Path)
    while ($cursor) {
        if (Test-Path -LiteralPath $cursor) {
            $item = Get-Item -LiteralPath $cursor -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Linked path is outside installer ownership: $cursor"
            }
        }
        $cursor = Split-Path -LiteralPath $cursor
    }
}

function Read-KcdHelperResult {
    param($Result, [string]$Action)
    if ($Result.ExitCode -ne 0 -or -not $Result.StdOut) {
        throw "$Action failed (exit $($Result.ExitCode)). $($Result.StdOut) $($Result.StdErr)"
    }
    $json = $Result.StdOut | ConvertFrom-Json
    if ($json.ok -eq $false) {
        throw "$Action failed. $($Result.StdOut)"
    }
    return $json
}

function Get-KcdRuntimeSnapshot {
    param([Parameter(Mandatory=$true)][string]$Directory)
    Assert-KcdUnlinkedPath $Directory
    if (-not (Test-Path -LiteralPath $Directory -PathType Container)) { throw "Runtime directory missing: $Directory" }
    $base = [IO.Path]::GetFullPath($Directory).TrimEnd('\')
    $items = @(Get-ChildItem -LiteralPath $base -Force -Recurse | Sort-Object FullName)
    $result = @()
    foreach ($item in $items) {
        Assert-KcdUnlinkedPath $item.FullName
        if ($item.PSIsContainer) { continue }
        $relative = $item.FullName.Substring($base.Length + 1).Replace('\','/')
        $result += @{ path = $relative; sha256 = (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash.ToLowerInvariant() }
    }
    return $result
}

function Test-KcdReplaceableLgplPath {
    param([string]$RelativePath)
    return $RelativePath.ToLowerInvariant() -in @(
        '_internal/pyside6/qt6core.dll', '_internal/pyside6/qt6gui.dll',
        '_internal/pyside6/qt6network.dll', '_internal/pyside6/qt6widgets.dll',
        '_internal/pyside6/pyside6.abi3.dll', '_internal/pyside6/qtcore.pyd',
        '_internal/pyside6/qtgui.pyd', '_internal/pyside6/qtnetwork.pyd', '_internal/pyside6/qtwidgets.pyd',
        '_internal/pyside6/plugins/platforms/qwindows.dll',
        '_internal/pyside6/plugins/styles/qmodernwindowsstyle.dll',
        '_internal/shiboken6/shiboken6.abi3.dll', '_internal/shiboken6/shiboken.pyd',
        '_internal/_soundfile_data/libsndfile_x64.dll'
    )
}

function Assert-KcdRuntimeSnapshot {
    param([Parameter(Mandatory=$true)][string]$Directory, [Parameter(Mandatory=$true)][AllowEmptyCollection()][object[]]$Expected)
    $expectedPaths = @{}
    foreach ($record in $Expected) {
        $relative = [string]$record.path
        $hash = [string]$record.sha256
        if (-not $relative -or $relative.StartsWith('/') -or $relative.Contains('\') -or
            @($relative.Split('/') | Where-Object { $_ -in @('', '.', '..') -or $_.Contains(':') }).Count -or
            $hash -notmatch '^[0-9a-fA-F]{64}$') { throw "Invalid runtime ownership record: $relative" }
        $key = $relative.ToLowerInvariant()
        if ($expectedPaths.ContainsKey($key)) { throw "Duplicate runtime ownership record: $relative" }
        $expectedPaths[$key] = $hash
    }
    foreach ($actual in @(Get-KcdRuntimeSnapshot $Directory)) {
        $key = $actual.path.ToLowerInvariant()
        if (-not $expectedPaths.ContainsKey($key) -or $actual.sha256 -ne $expectedPaths[$key]) {
            throw "Runtime differs from its transaction snapshot: $($actual.path)"
        }
        $expectedPaths.Remove($key)
    }
    if ($expectedPaths.Count) { throw "Runtime is missing files from its transaction snapshot: $Directory" }
}

function Write-KcdTransactionJournal {
    param([Parameter(Mandatory=$true)][string]$Path, [Parameter(Mandatory=$true)]$Journal)
    Assert-KcdUnlinkedPath $Path
    $temporary = "$Path.$PID.tmp"
    Assert-KcdUnlinkedPath $temporary
    $bytes = [Text.UTF8Encoding]::new($false).GetBytes(($Journal | ConvertTo-Json -Depth 15))
    $stream = [IO.File]::Open($temporary, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $stream.Write($bytes, 0, $bytes.Length); $stream.Flush($true) } finally { $stream.Dispose() }
    if ([IO.File]::Exists($Path)) { [IO.File]::Replace($temporary, $Path, [NullString]::Value) }
    else { [IO.File]::Move($temporary, $Path) }
}

function Get-KcdBytesSha256 {
    param([Parameter(Mandatory=$true)][AllowEmptyCollection()][byte[]]$Bytes)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($Bytes))).Replace('-', '').ToLowerInvariant() } finally { $sha.Dispose() }
}

function Read-KcdTransactionJournal {
    param([Parameter(Mandatory=$true)][string]$InstallDir)
    $path = Join-Path $InstallDir '.kcdlj-update-transaction.json'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
    Assert-KcdUnlinkedPath $path
    $journal = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($journal.schema -ne 1 -or $journal.install_dir -ne $InstallDir -or $journal.phase -notin @('prepared','committed')) {
        throw "Invalid update transaction journal: $path"
    }
    if ($journal.old_exe_sha256 -and $journal.old_exe_sha256 -notmatch '^[0-9a-fA-F]{64}$') { throw 'Invalid previous EXE checksum in transaction journal.' }
    if ($journal.new_exe_sha256 -notmatch '^[0-9a-fA-F]{64}$') { throw 'Invalid new EXE checksum in transaction journal.' }
    if ($journal.old_manifest_base64) {
        try { $bytes = [Convert]::FromBase64String([string]$journal.old_manifest_base64) } catch { throw 'Invalid previous manifest in transaction journal.' }
        if ((Get-KcdBytesSha256 $bytes) -ne $journal.old_manifest_sha256) { throw 'Previous manifest checksum does not match the transaction journal.' }
        $oldManifest = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
        if ($oldManifest.install_dir -ne $InstallDir -or $oldManifest.app -ne 'KCD2 Language Journal Desktop') { throw 'Previous manifest does not identify this installation.' }
        $records = @($oldManifest.files | Where-Object { $_.path -like '_internal/*' } | ForEach-Object { @{path=([string]$_.path).Substring(10);sha256=$_.sha256} })
        $overridden = @{}
        foreach ($entry in @($journal.old_lgpl_overrides)) {
            if (-not $entry) { continue }
            $rel = [string]$entry.path
            $key = $rel.ToLowerInvariant()
            if (-not (Test-KcdReplaceableLgplPath $rel) -or $entry.sha256 -notmatch '^[0-9a-fA-F]{64}$' -or $overridden.ContainsKey($key)) { throw 'Invalid modified-library record in transaction journal.' }
            $matching = @($records | Where-Object { ('_internal/' + $_.path).ToLowerInvariant() -eq $key })
            if ($matching.Count -ne 1) { throw 'Modified library is absent from previous manifest.' }
            $matching[0].sha256 = $entry.sha256
            $overridden[$key] = $true
        }
        $journal | Add-Member -NotePropertyName validated_old_files -NotePropertyValue $records
        $oldExe = @($oldManifest.files | Where-Object { $_.path -eq 'KCD2LanguageJournalDesktop.exe' })
        if ($journal.old_exe_sha256 -and ($oldExe.Count -ne 1 -or $oldExe[0].sha256 -ne $journal.old_exe_sha256)) { throw 'Previous executable does not match the previous manifest.' }
    } elseif ($journal.old_exe_sha256 -or $journal.had_old_runtime) { throw 'Previous installation manifest is required for recovery.' }
    return $journal
}

function Assert-KcdPartialRuntimeOwned {
    param([string]$Directory, [object[]]$Expected)
    if (-not (Test-Path -LiteralPath $Directory)) { return }
    $known = @{}
    foreach ($record in $Expected) {
        $path = [string]$record.path
        if (-not $path -or $path.StartsWith('/') -or $path.Contains('\') -or
            @($path.Split('/') | Where-Object { $_ -in @('', '.', '..') -or $_.Contains(':') }).Count -or
            $record.sha256 -notmatch '^[0-9a-fA-F]{64}$') { throw 'Invalid transaction runtime entry.' }
        $key = $path.ToLowerInvariant()
        if ($known.ContainsKey($key)) { throw 'Duplicate transaction runtime entry.' }
        $known[$key] = $true
    }
    foreach ($item in Get-ChildItem -LiteralPath $Directory -Recurse -Force) {
        Assert-KcdUnlinkedPath $item.FullName
        if ($item.PSIsContainer) { continue }
        $relative = $item.FullName.Substring($Directory.TrimEnd('\').Length + 1).Replace('\','/').ToLowerInvariant()
        if (-not $known.ContainsKey($relative)) { throw "Unexpected file in transaction directory: $($item.FullName)" }
    }
}

function Invoke-KcdRecoverUpdate {
    param([Parameter(Mandatory=$true)][string]$InstallDir)
    $state = Read-KcdTransactionJournal $InstallDir
    if (-not $state) { return }
    $journalPath = Join-Path $InstallDir '.kcdlj-update-transaction.json'
    $manifest = Join-Path $InstallDir 'install_manifest.json'
    $exe = Join-Path $InstallDir 'KCD2LanguageJournalDesktop.exe'
    $exeBackup = "$exe.kcdlj-previous"
    $exeStage = "$exe.kcdlj-staged"
    $runtime = Join-Path $InstallDir '_internal'
    $backup = Join-Path $InstallDir '_internal.kcdlj-previous'
    $stage = Join-Path $InstallDir '_internal.kcdlj-staged'
    $restore = Join-Path $InstallDir '_internal.kcdlj-restore'
    foreach ($path in @($journalPath,$manifest,$exe,$exeBackup,$exeStage,$runtime,$backup,$stage,$restore)) { Assert-KcdUnlinkedPath $path }
    $oldFiles = if ($state.validated_old_files) { @($state.validated_old_files) } else { @() }
    $newFiles = @($state.new_files)
    Assert-KcdPartialRuntimeOwned $stage $newFiles
    Assert-KcdPartialRuntimeOwned $restore $oldFiles
    Assert-KcdPartialRuntimeOwned $backup $oldFiles
    if ($state.phase -eq 'committed') {
        if (-not $state.new_manifest_sha256 -or -not (Test-Path -LiteralPath $manifest) -or
            (Get-FileHash -LiteralPath $manifest).Hash -ne $state.new_manifest_sha256) { throw 'Committed manifest does not match the transaction.' }
        if (-not (Test-Path -LiteralPath $exe) -or (Get-FileHash -LiteralPath $exe).Hash -ne $state.new_exe_sha256) { throw 'Committed executable does not match the transaction.' }
        Assert-KcdRuntimeSnapshot $runtime $newFiles
    } else {
        $runtimeAlreadyRestored = $false
        $manifestHash = if (Test-Path -LiteralPath $manifest) { (Get-FileHash -LiteralPath $manifest).Hash } else { '' }
        if ($manifestHash -and $manifestHash -ne $state.old_manifest_sha256 -and $manifestHash -ne $state.new_manifest_sha256) { throw 'Current manifest differs from both transaction snapshots.' }
        if ($state.had_old_runtime) {
            if (Test-Path -LiteralPath $backup) {
                Assert-KcdRuntimeSnapshot $backup $oldFiles
                if (Test-Path -LiteralPath $runtime) {
                    try { Assert-KcdRuntimeSnapshot $runtime $oldFiles; $runtimeAlreadyRestored = $true }
                    catch { Assert-KcdRuntimeSnapshot $runtime $newFiles }
                }
            } else {
                if (-not (Test-Path -LiteralPath $runtime)) { throw 'Previous runtime and backup are missing.' }
                Assert-KcdRuntimeSnapshot $runtime $oldFiles
            }
        } else {
            if (Test-Path -LiteralPath $backup) { throw 'Unexpected previous runtime backup.' }
            if (Test-Path -LiteralPath $runtime) { Assert-KcdRuntimeSnapshot $runtime $newFiles }
        }
        if (Test-Path -LiteralPath $exeBackup) {
            if (-not $state.old_exe_sha256) { throw 'Unexpected previous executable backup.' }
            if ((Get-FileHash -LiteralPath $exeBackup).Hash -ne $state.old_exe_sha256 -and
                (-not (Test-Path -LiteralPath $exe) -or (Get-FileHash -LiteralPath $exe).Hash -ne $state.old_exe_sha256)) {
                throw 'Previous executable backup checksum mismatch.'
            }
        }
        if (Test-Path -LiteralPath $exe) {
            $hash = (Get-FileHash -LiteralPath $exe).Hash
            if ($hash -ne $state.old_exe_sha256 -and $hash -ne $state.new_exe_sha256) { throw 'Current executable differs from both transaction snapshots.' }
        } elseif ($state.old_exe_sha256 -and -not (Test-Path -LiteralPath $exeBackup)) { throw 'Previous executable and backup are missing.' }
        if ($state.had_old_runtime -and (Test-Path -LiteralPath $backup) -and -not $runtimeAlreadyRestored) {
            if (Test-Path -LiteralPath $restore) { Remove-Item -LiteralPath $restore -Recurse -Force }
            Copy-Item -LiteralPath $backup -Destination $restore -Recurse
            Assert-KcdRuntimeSnapshot $restore $oldFiles
            if (Test-Path -LiteralPath $runtime) { Remove-Item -LiteralPath $runtime -Recurse -Force }
            Move-Item -LiteralPath $restore -Destination $runtime
        } elseif (-not $state.had_old_runtime -and (Test-Path -LiteralPath $runtime)) {
            Remove-Item -LiteralPath $runtime -Recurse -Force
        }
        if ($state.old_exe_sha256) {
            if (-not (Test-Path -LiteralPath $exe) -or (Get-FileHash -LiteralPath $exe).Hash -ne $state.old_exe_sha256) {
                if (-not (Test-Path -LiteralPath $exeBackup)) { throw 'Previous executable backup is missing.' }
                Copy-Item -LiteralPath $exeBackup -Destination $exeStage -Force
                if ((Get-FileHash -LiteralPath $exeStage).Hash -ne $state.old_exe_sha256) { throw 'Restored executable checksum mismatch.' }
                if ([IO.File]::Exists($exe)) { [IO.File]::Replace($exeStage, $exe, [NullString]::Value) } else { [IO.File]::Move($exeStage, $exe) }
            }
        } elseif (Test-Path -LiteralPath $exe) { Remove-Item -LiteralPath $exe -Force }
        if ($state.old_manifest_base64) {
            $oldBytes = [Convert]::FromBase64String([string]$state.old_manifest_base64)
            $manifestTemp = "$manifest.kcdlj-restore"
            Assert-KcdUnlinkedPath $manifestTemp
            [IO.File]::WriteAllBytes($manifestTemp, $oldBytes)
            if ([IO.File]::Exists($manifest)) { [IO.File]::Replace($manifestTemp, $manifest, [NullString]::Value) } else { [IO.File]::Move($manifestTemp, $manifest) }
            if ((Get-FileHash -LiteralPath $manifest).Hash -ne $state.old_manifest_sha256) { throw 'Restored manifest checksum mismatch.' }
        } elseif (Test-Path -LiteralPath $manifest) { Remove-Item -LiteralPath $manifest -Force }
        if ($state.had_old_runtime) { Assert-KcdRuntimeSnapshot $runtime $oldFiles }
        if ($state.old_exe_sha256 -and (Get-FileHash -LiteralPath $exe).Hash -ne $state.old_exe_sha256) { throw 'Restored executable checksum mismatch.' }
    }
    # Backups survive until the selected state has been verified in full.
    foreach ($dir in @($stage,$restore,$backup)) { if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir -Recurse -Force } }
    foreach ($file in @($exeBackup,$exeStage)) { if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force } }
    Remove-Item -LiteralPath $journalPath -Force
}
