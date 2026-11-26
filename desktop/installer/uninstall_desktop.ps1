[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs\KCD2LanguageJournal'),
    [string]$DesktopDir = ([Environment]::GetFolderPath('Desktop')),
    [string]$StartMenuDir = (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'),
    [string]$DataDir = '',
    [string]$SteamPath = '',
    [switch]$KeepSteamIntegration,
    [switch]$RemoveUserData
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $PSScriptRoot 'maintenance.ps1')
$InstallDir = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
Assert-KcdUnlinkedPath $InstallDir

# Do not discard the ownership record while an interrupted update may need it.
foreach ($pending in @('_internal.kcdlj-staged', '_internal.kcdlj-previous',
                       'KCD2LanguageJournalDesktop.exe.kcdlj-previous',
                       '.kcdlj-update-transaction.json')) {
    $pendingPath = Join-Path $InstallDir $pending
    Assert-KcdUnlinkedPath $pendingPath
    if (Test-Path -LiteralPath $pendingPath) {
        throw "Interrupted update needs recovery before uninstall: $pendingPath"
    }
}

$manifestPath = Join-Path $InstallDir 'install_manifest.json'
if (-not (Test-Path -LiteralPath $manifestPath)) {
    throw "Installation manifest missing: $manifestPath"
}
Assert-KcdUnlinkedPath $manifestPath
$manifestObj = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($manifestObj.install_dir -ne $InstallDir -or $manifestObj.app -ne 'KCD2 Language Journal Desktop') {
    throw "Invalid installation manifest: $manifestPath"
}
if (-not $SteamPath -and $manifestObj.steam_path) { $SteamPath = [string]$manifestObj.steam_path }

$resolvedDataDir = if ($DataDir) {
    $DataDir
} elseif ($manifestObj -and $manifestObj.data_dir) {
    [string]$manifestObj.data_dir
} elseif ($env:KCDLJ_DATA_DIR) {
    $env:KCDLJ_DATA_DIR
} else {
    Join-Path $env:LOCALAPPDATA 'KCD2LanguageJournal'
}

$resolvedDataDir = [IO.Path]::GetFullPath($resolvedDataDir).TrimEnd('\')
$gameDir = if ($manifestObj.game_dir) { [IO.Path]::GetFullPath($manifestObj.game_dir).TrimEnd('\') } else { '' }
Assert-KcdDisjointDirectories $InstallDir $resolvedDataDir $gameDir
if ($manifestObj.game_files -and (Get-Process -Name KingdomCome -ErrorAction SilentlyContinue)) {
    throw 'Close Kingdom Come: Deliverance II before removing game components.'
}
$normInstall = $InstallDir.ToLowerInvariant()
$exePath = Join-Path $InstallDir 'KCD2LanguageJournalDesktop.exe'
Assert-KcdUnlinkedPath $exePath
if (Test-Path -LiteralPath $exePath) {
    $priorExe = $manifestObj.files | Where-Object { $_.path -eq 'KCD2LanguageJournalDesktop.exe' } | Select-Object -First 1
    if ((Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash -ne $priorExe.sha256) {
        throw "Installed EXE differs from its manifest. Retained: $exePath"
    }
    Stop-KcdJournalForMaintenance $exePath $resolvedDataDir $manifestObj.version
}

function Invoke-KcdHelper {
    param(
        [string]$Exe,
        [string[]]$Arguments
    )
    $quoted = foreach ($a in $Arguments) {
        if ($a -match '[\s"]') { '"' + ($a -replace '"', '\"') + '"' } else { $a }
    }
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Exe
    $psi.Arguments = ($quoted -join ' ')
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [Text.UTF8Encoding]::new($false)
    $psi.StandardErrorEncoding = [Text.UTF8Encoding]::new($false)
    $proc = [System.Diagnostics.Process]::Start($psi)
    $stdOut = $proc.StandardOutput.ReadToEnd()
    $stdErr = $proc.StandardError.ReadToEnd()
    $proc.WaitForExit()
    return @{ ExitCode = $proc.ExitCode; StdOut = $stdOut; StdErr = $stdErr }
}

$prevDataEnv = $env:KCDLJ_DATA_DIR
$env:KCDLJ_DATA_DIR = $resolvedDataDir
try {
    $wrapperPath = Join-Path $resolvedDataDir 'steam_launch_wrapper.cmd'
    $steamState = Join-Path $resolvedDataDir 'steam_launch_state.json'
    $wrapperOwned = $false
    if (Test-Path -LiteralPath $wrapperPath) {
        $wTxt = Get-Content -LiteralPath $wrapperPath -Raw -Encoding UTF8
        $wrapperOwned = $wTxt -and $wTxt.IndexOf($exePath, [StringComparison]::OrdinalIgnoreCase) -ge 0
    }
    $savedSteam = $false
    if (Test-Path -LiteralPath $steamState) {
        $state = Get-Content -LiteralPath $steamState -Raw -Encoding UTF8 | ConvertFrom-Json
        $savedSteam = @($state.profiles.PSObject.Properties | Where-Object { $_.Value.target_path -eq $exePath }).Count -gt 0
    }
    if (-not $KeepSteamIntegration -and ($SteamPath -or $wrapperOwned -or $savedSteam)) {
        if ((-not $SteamPath -or (Test-Path -LiteralPath (Join-Path $SteamPath 'steam.exe'))) -and
            (Get-Process -Name steam -ErrorAction SilentlyContinue)) {
            throw 'Exit Steam before restoring LaunchOptions.'
        }
        if (-not (Test-Path -LiteralPath $exePath)) {
            throw 'The EXE is required to verify Steam LaunchOptions restoration. Restore it from the same beta ZIP.'
        }
        $unArgs = @('--install-helper', '--steam-unconfigure', '--data-dir', $resolvedDataDir)
        if ($SteamPath) { $unArgs += @('--steam-path', $SteamPath) }
        Read-KcdHelperResult (Invoke-KcdHelper -Exe $exePath -Arguments $unArgs) 'Restore and verify Steam LaunchOptions' | Out-Null
    }

    if ($manifestObj.game_files) {
        if (Test-Path -LiteralPath $exePath) {
            $removed = Read-KcdHelperResult (Invoke-KcdHelper -Exe $exePath -Arguments @('--install-helper', '--remove-game', '--manifest', $manifestPath, '--data-dir', $resolvedDataDir)) 'Remove game components'
            foreach ($entry in $removed.preserved) {
                Write-Warning "Preserved modified game component: $($entry.path)"
            }
        } else {
            if (-not $gameDir -or -not (Test-Path -LiteralPath (Join-Path $gameDir 'Bin\Win64MasterMasterSteamPGO\KingdomCome.exe'))) {
                throw 'Cannot verify the game directory from the installation manifest.'
            }
            $allow = @(
                'bin/win64mastermastersteampgo/lj_sfw_flush.asi',
                'bin/win64mastermastersteampgo/kcd2_journalbridge.asi',
                'mods/lj_uiprobe/mod.manifest',
                'mods/lj_uiprobe/data/lj_uiprobe.pak'
            )
            foreach ($entry in $manifestObj.game_files) {
                $rel = ([string]$entry.rel).Replace('\', '/').ToLowerInvariant()
                if ($entry.owned_by_us -ne $true -or $rel -notin $allow) {
                    throw "Invalid game component ownership record: $($entry.path)"
                }
                $expected = [IO.Path]::GetFullPath((Join-Path $gameDir $rel))
                if ($expected -ne [string]$entry.path) { throw "Game component lies outside the verified path: $($entry.path)" }
                Assert-KcdUnlinkedPath $expected
                if (-not (Test-Path -LiteralPath $expected -PathType Leaf)) { continue }
                if ((Get-FileHash -LiteralPath $expected -Algorithm SHA256).Hash -ne $entry.sha256) {
                    Write-Warning "Preserved modified game component: $expected"
                    continue
                }
                Remove-Item -LiteralPath $expected
            }
        }
    }
} finally {
    $env:KCDLJ_DATA_DIR = $prevDataEnv
}

# 4. Remove shortcuts
$shortcutTargets = @()
if ($manifestObj -and $manifestObj.shortcuts) {
    $shortcutTargets += @($manifestObj.shortcuts)
}
foreach ($dir in @($DesktopDir, $StartMenuDir)) {
    if ($dir) { $shortcutTargets += (Join-Path $dir 'KCD2 Language Journal.lnk') }
}
foreach ($lnk in ($shortcutTargets | Select-Object -Unique)) {
    if ($lnk -and (Test-Path -LiteralPath $lnk)) {
        $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
        if ($shortcut.TargetPath -eq $exePath -or
            ($shortcut.TargetPath -like '*\wscript.exe' -and $shortcut.Arguments -eq ('"' + (Join-Path $InstallDir 'Launch_Desktop.vbs') + '"'))) {
            Remove-Item -LiteralPath $lnk -Force
        }
    }
}

# Remove files recorded by the installer, then empty application directories.
$directories = @($InstallDir)
foreach ($file in $manifestObj.files) {
    $path = [IO.Path]::GetFullPath((Join-Path $InstallDir ([string]$file.path)))
    if (-not $path.StartsWith($InstallDir + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "Invalid installed file path: $path"
    }
    if ($path -eq $manifestPath) { continue }
    Assert-KcdUnlinkedPath $path
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
    if ($file.user_modified -eq $true -and (Test-KcdReplaceableLgplPath ([string]$file.path))) {
        Write-Warning "Preserved user-replaced LGPL library: $path"
        continue
    }
    if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $file.sha256) {
        Write-Warning "Preserved modified installed file: $path"
        continue
    }
    Remove-Item -LiteralPath $path -Force
    $parent = Split-Path -LiteralPath $path
    while ($parent -and $parent -ne $InstallDir) {
        $directories += $parent
        $parent = Split-Path -LiteralPath $parent
    }
}
Remove-Item -LiteralPath $manifestPath -Force
foreach ($directory in ($directories | Sort-Object -Unique | Sort-Object Length -Descending)) {
    if ((Test-Path -LiteralPath $directory) -and -not (Get-ChildItem -LiteralPath $directory -Force | Select-Object -First 1)) {
        Remove-Item -LiteralPath $directory
    }
}

# 6. Preserve user history, profiles, and vocabulary unless -RemoveUserData was explicitly passed
if ($RemoveUserData) {
    Assert-KcdUnlinkedPath $resolvedDataDir
    if (Test-Path -LiteralPath $resolvedDataDir) {
        Remove-Item -LiteralPath $resolvedDataDir -Recurse -Force
    }
}

Write-Host "Uninstalled KCD2 Language Journal Desktop (user data preserved unless -RemoveUserData was passed)."
