[CmdletBinding()]
param(
    [string]$ZipPath = '',
    [string]$PythonExe = 'python',
    [switch]$KeepArtifacts
)
$ErrorActionPreference = 'Stop'

$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
. (Join-Path $root 'desktop\installer\maintenance.ps1')
if (-not $ZipPath) { $ZipPath = Join-Path $root "desktop\release\KCD2_Language_Journal_$KcdReleaseVersion.zip" }
$ZipPath = (Get-Item -LiteralPath $ZipPath).FullName
$PythonExe = (Get-Command $PythonExe -ErrorAction Stop).Source

function Invoke-KcdProc {
    param(
        [string]$ExePath,
        [string[]]$Arguments,
        [string]$StdInText = ''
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
    $psi.StandardOutputEncoding = [Text.UTF8Encoding]::new($false)
    $psi.StandardErrorEncoding = [Text.UTF8Encoding]::new($false)
    if ($StdInText) {
        $psi.RedirectStandardInput = $true
    }
    $proc = [System.Diagnostics.Process]::Start($psi)
    if ($StdInText) {
        $proc.StandardInput.Write($StdInText)
        $proc.StandardInput.Close()
    }
    $outTask = $proc.StandardOutput.ReadToEndAsync()
    $errTask = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit(60000) -or -not [Threading.Tasks.Task]::WaitAll(@($outTask, $errTask), 10000)) { throw "Timed out: $ExePath $($Arguments -join ' ')" }
    return @{ ExitCode = $proc.ExitCode; StdOut = $outTask.Result; StdErr = $errTask.Result }
}

# Use a non-TEMP scratch root so installed EXE is outside %TEMP% (P1.1 rejects %TEMP% targets)
$randTag = [Guid]::NewGuid().ToString('N').Substring(0, 8)
$verifyRoot = Join-Path $root ("logs\KCD2LJ_BetaVerify_$randTag")
$installDir = Join-Path $verifyRoot 'Тест Программ\KCD2 Journal Beta'
$dataDir = Join-Path $verifyRoot 'Данные Пользователя\KCD2LJ'
$desktopDir = Join-Path $verifyRoot 'Desktop'
$startMenuDir = Join-Path $verifyRoot 'StartMenu'
$fakeGame = Join-Path $verifyRoot 'Games\KingdomComeDeliverance2'
$fakeSteam = Join-Path $verifyRoot 'Steam'
$fakeVdf = Join-Path $fakeSteam 'userdata\777777\config\localconfig.vdf'
$bundleExtract = Join-Path $verifyRoot 'Extracted ZIP'
$bootTemp = Join-Path $verifyRoot 'Bootloader temp'
$exePath = Join-Path $installDir 'KCD2LanguageJournalDesktop.exe'

New-Item -ItemType Directory -Path (Join-Path $fakeGame 'Bin\Win64MasterMasterSteamPGO') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $fakeGame 'Localization') -Force | Out-Null
New-Item -ItemType Directory -Path (Split-Path -Parent $fakeVdf) -Force | Out-Null

# Minimal fake KingdomCome.exe + English_xml.pak
[IO.File]::WriteAllBytes((Join-Path $fakeGame 'Bin\Win64MasterMasterSteamPGO\KingdomCome.exe'), [byte[]]@(0x4D, 0x5A))
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public static class KcdTestWindows
{
    private delegate bool EnumCallback(IntPtr window, IntPtr ignored);
    [DllImport("user32.dll")] private static extern bool EnumWindows(EnumCallback callback, IntPtr ignored);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowText(IntPtr window, StringBuilder title, int maxCount);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out int pid);
    [DllImport("user32.dll")] private static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);

    public sealed class Entry
    {
        public IntPtr Handle { get; set; }
        public int Id { get; set; }
        public string Title { get; set; }
    }

    public static Entry[] FindJournalWindows()
    {
        var windows = new List<Entry>();
        EnumWindows((window, ignored) => {
            if (!IsWindowVisible(window)) return true;
            var title = new StringBuilder(256);
            GetWindowText(window, title, title.Capacity);
            string text = title.ToString();
            if (text.IndexOf("Language Journal", StringComparison.OrdinalIgnoreCase) < 0) return true;
            int pid;
            GetWindowThreadProcessId(window, out pid);
            windows.Add(new Entry { Handle = window, Id = pid, Title = text });
            return true;
        }, IntPtr.Zero);
        return windows.ToArray();
    }

    public static bool Close(IntPtr window)
    {
        return PostMessage(window, 0x0010, IntPtr.Zero, IntPtr.Zero);
    }
}
'@
[IO.Compression.ZipFile]::ExtractToDirectory($ZipPath, $bundleExtract)
$bundleDir = (Get-ChildItem -LiteralPath $bundleExtract -Directory | Select-Object -First 1).FullName
. (Join-Path $bundleDir 'maintenance.ps1')
$installPs1 = Join-Path $bundleDir 'install_desktop.ps1'
$sums = @(Get-Content -LiteralPath (Join-Path $bundleDir 'SHA256SUMS.txt'))
foreach ($entry in $sums) {
    $hash, $relative = $entry -split '  ', 2
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $bundleDir $relative)).Hash -ne $hash) {
        throw "Invalid release checksum for $relative"
    }
}
if (@(Get-ChildItem -LiteralPath $bundleDir -File -Recurse).Count -ne ($sums.Count + 1)) {
    throw 'Archive contains untracked files'
}
Write-Host "ZIP verified: $($sums.Count) SHA-256 entries"
$pakPath = Join-Path $fakeGame 'Localization\English_xml.pak'
$zip = [IO.Compression.ZipFile]::Open($pakPath, 'Create')
$entry = $zip.CreateEntry('text_ui_dialog.xml')
$sw = New-Object IO.StreamWriter($entry.Open())
$sw.Write('<Table><Row><Cell>demo_k</Cell><Cell>Hello</Cell></Row></Table>')
$sw.Dispose()
$zip.Dispose()

# Pre-existing third-party dinput8.dll and KCD2_SoundFramework.asi (must NOT be overwritten or deleted)
$tpDinput = Join-Path $fakeGame 'Bin\Win64MasterMasterSteamPGO\dinput8.dll'
$tpSfw = Join-Path $fakeGame 'Bin\Win64MasterMasterSteamPGO\KCD2_SoundFramework.asi'
$tpIni = Join-Path $fakeGame 'Bin\Win64MasterMasterSteamPGO\KCD2_SoundFramework.ini'
[IO.File]::WriteAllText($tpDinput, 'THIRD_PARTY_LOADER_MARKER')
[IO.File]::WriteAllText($tpSfw, 'THIRD_PARTY_SFW_MARKER')
[IO.File]::WriteAllText($tpIni, "[Debug]`r`nSpeakLog=`r`n")

$vdfOriginal = @'
"UserLocalConfigStore"
{
	"Software"
	{
		"Valve"
		{
			"Steam"
			{
				"apps"
				{
					"1771300"
					{
						"LastPlayed"		"1795378226"
						"LaunchOptions"		"-devmode -noborder"
					}
				}
			}
		}
	}
}
'@
[IO.File]::WriteAllText($fakeVdf, $vdfOriginal)

$origPath = $env:PATH
$origData = $env:KCDLJ_DATA_DIR
$origGame = $env:KCD2_GAME_DIR
$origStrictIsolation = $env:KCDLJ_STRICT_TEST_ISOLATION
$origTemp = $env:TEMP
$origTmp = $env:TMP
$origStrict = $env:PYINSTALLER_STRICT_UNPACK_MODE
$passed = $false

function Wait-Kcd {
    param([scriptblock]$Check, [string]$Failure, [int]$Seconds = 60)
    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    do {
        $value = & $Check
        if ($value) { return $value }
        Start-Sleep -Milliseconds 150
    } while ([DateTime]::UtcNow -lt $deadline)
    throw $Failure
}

function Get-KcdProcesses {
    Get-CimInstance Win32_Process -Filter "Name='KCD2LanguageJournalDesktop.exe'" |
        Where-Object { $_.ExecutablePath -eq $exePath }
}

function Get-KcdWindow {
    param([int]$ExcludeId = 0)
    $ids = @(Get-KcdProcesses | ForEach-Object { [int]$_.ProcessId })
    [KcdTestWindows]::FindJournalWindows() |
        Where-Object { $_.Id -ne $ExcludeId -and $_.Id -in $ids } |
        Select-Object -First 1
}

function Assert-CleanExit {
    param($Process, [string]$Scenario)
    if (-not $Process.WaitForExit(60000)) { throw "$Scenario did not exit. Review dialogs from PID $($Process.Id)." }
    if ($Process.ExitCode -ne 0) { throw "$Scenario returned $($Process.ExitCode)" }
}

function Get-ExtractionPaths {
    @(Get-ChildItem -LiteralPath $bootTemp -Directory -Filter '_MEI*' | ForEach-Object FullName)
}

try {
    # Restrict PATH to exclude Python completely!
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot;$env:SystemRoot\System32\WindowsPowerShell\v1.0"
    $env:KCDLJ_DATA_DIR = $dataDir
    $env:KCD2_GAME_DIR = $fakeGame
    $env:KCDLJ_STRICT_TEST_ISOLATION = '1'
    New-Item -ItemType Directory -Path $bootTemp -Force | Out-Null
    $env:TEMP = $bootTemp
    $env:TMP = $bootTemp
    $env:PYINSTALLER_STRICT_UNPACK_MODE = '1'

    Write-Host '=== SCENARIO A: Clean Install (no Python in PATH, Cyrillic+spaces path) ==='
    & powershell -NoProfile -ExecutionPolicy Bypass -File $installPs1 `
        -InstallDir $installDir `
        -DesktopDir $desktopDir `
        -StartMenuDir $startMenuDir `
        -GameDir $fakeGame `
        -DataDir $dataDir `
        -SteamPath $fakeSteam `
        -ConfigureSteam `
        -NoPrompt
    if ($LASTEXITCODE -ne 0) { throw "Install failed: $LASTEXITCODE" }

    $exePath = Join-Path $installDir 'KCD2LanguageJournalDesktop.exe'
    if (-not (Test-Path -LiteralPath $exePath)) { throw "Installed EXE missing: $exePath" }
    $runtimeSource = Join-Path $bundleDir '_internal'
    $runtimeInstalled = Join-Path $installDir '_internal'
    if (-not (Test-Path -LiteralPath $runtimeInstalled)) { throw 'Installed runtime directory missing' }
    foreach ($f in Get-ChildItem -LiteralPath $runtimeSource -Recurse -File) {
        $relative = $f.FullName.Substring($runtimeSource.Length + 1)
        $installedFile = Join-Path $runtimeInstalled $relative
        if (-not (Test-Path -LiteralPath $installedFile) -or
            (Get-FileHash -LiteralPath $f.FullName).Hash -ne (Get-FileHash -LiteralPath $installedFile).Hash) {
            throw "Installed runtime differs from package: $relative"
        }
    }
    foreach ($name in @('THIRD_PARTY_LICENSES.md', 'README_BETA.md', 'INDEPENDENT_TESTERS_RU_EN.md')) {
        $source = Join-Path $bundleDir $name
        $installed = Join-Path $runtimeInstalled $name
        if (-not (Test-Path -LiteralPath $installed -PathType Leaf) -or
            (Get-FileHash -LiteralPath $source).Hash -ne (Get-FileHash -LiteralPath $installed).Hash) {
            throw "Installed documentation differs from package: $name"
        }
    }
    $licenseSource = Join-Path $bundleDir 'licenses'
    foreach ($file in Get-ChildItem -LiteralPath $licenseSource -Recurse -File) {
        $relative = $file.FullName.Substring($licenseSource.Length + 1)
        $installed = Join-Path (Join-Path $runtimeInstalled 'licenses') $relative
        if (-not (Test-Path -LiteralPath $installed -PathType Leaf) -or
            (Get-FileHash -LiteralPath $file.FullName).Hash -ne (Get-FileHash -LiteralPath $installed).Hash) {
            throw "Installed license differs from package: $relative"
        }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $desktopDir 'KCD2 Language Journal.lnk'))) { throw 'Desktop shortcut missing' }
    if (-not (Test-Path -LiteralPath (Join-Path $fakeGame 'Bin\Win64MasterMasterSteamPGO\lj_sfw_flush.asi'))) { throw 'lj_sfw_flush.asi missing' }
    if (-not (Test-Path -LiteralPath (Join-Path $fakeGame 'Bin\Win64MasterMasterSteamPGO\KCD2_JournalBridge.asi'))) { throw 'KCD2_JournalBridge.asi missing' }
    if ((Get-Content -LiteralPath $tpDinput -Raw) -ne 'THIRD_PARTY_LOADER_MARKER') { throw 'Third-party dinput8.dll overwritten!' }

    # Check dependency diagnostics & clean SpeakLog fix
    $depRes = Invoke-KcdProc -ExePath $exePath -Arguments @('--install-helper', '--check-deps', '--game-dir', $fakeGame, '--data-dir', $dataDir)
    if ($depRes.ExitCode -ne 0) { throw "check-deps failed: $($depRes.StdErr)" }
    $depJson = $depRes.StdOut | ConvertFrom-Json
    if ($depJson.sound_framework_ini.status -ne 'speaklog_disabled') { throw "Expected speaklog_disabled, got $($depJson.sound_framework_ini.status)" }

    $fixRes = Invoke-KcdProc -ExePath $exePath -Arguments @('--install-helper', '--fix-speaklog', '--game-dir', $fakeGame, '--data-dir', $dataDir)
    if ($fixRes.ExitCode -ne 0) { throw "fix-speaklog failed: $($fixRes.StdErr)" }

    $depRes2 = Invoke-KcdProc -ExePath $exePath -Arguments @('--install-helper', '--check-deps', '--game-dir', $fakeGame, '--data-dir', $dataDir)
    $depJson2 = $depRes2.StdOut | ConvertFrom-Json
    if (-not $depJson2.ready_for_capture) { throw 'Expected ready_for_capture=true after fix-speaklog' }

    # Audio worker smoke test from installed EXE (no Python in PATH)
    $awRes = Invoke-KcdProc -ExePath $exePath -Arguments @('--audio-worker') -StdInText "{`"command`":`"status`"}`n{`"command`":`"quit`"}`n"
    if ($awRes.ExitCode -ne 0 -or @($awRes.StdOut.Trim() -split '\r?\n').Count -ne 2 -or $awRes.StdOut -notmatch '"ok":\s*true') { throw "Audio worker failed: $($awRes.StdOut) $($awRes.StdErr)" }

    Write-Host '=== SCENARIO B: WM_CLOSE, restart, HUD, attached worker and independent capture ==='
    $sfwLog = Join-Path $fakeGame 'Bin\Win64MasterMasterSteamPGO\KCD2_SoundFramework.log'
    [IO.File]::WriteAllText((Join-Path $fakeGame 'kcd.log'), '')
    [IO.File]::WriteAllText($sfwLog, '')
    [IO.File]::WriteAllText((Join-Path $dataDir 'capture_settings.json'), '{"audio_pak_index_cache":true,"ui_mode":"classic_scaleform","ui_locale":"en"}')
    $gui = Start-Process -FilePath $exePath -ArgumentList '--start-hidden' -PassThru -WindowStyle Normal
    $pidPath = Join-Path $dataDir 'supervisor.pid'
    $hbPath = Join-Path $dataDir 'supervisor.heartbeat'
    Wait-Kcd { Test-Path -LiteralPath $hbPath } 'Supervisor did not start' | Out-Null
    $supervisorId = [int](Get-Content -LiteralPath $pidPath -Raw)
    $dbPath = Join-Path $dataDir 'journal.db'
    $counts = Join-Path $verifyRoot 'sqlite_counts.py'
    @'
import sqlite3
import sys
from pathlib import Path
with sqlite3.connect(Path(sys.argv[1]).as_uri() + "?mode=ro", uri=True) as db:
    print(db.execute("SELECT COUNT(*) FROM events").fetchone()[0],
          db.execute("SELECT COUNT(*) FROM vocabulary").fetchone()[0])
'@ | Set-Content -Encoding UTF8 -LiteralPath $counts
    $firstCounts = & $PythonExe $counts $dbPath
    if ($LASTEXITCODE -ne 0 -or $firstCounts -ne '0 0') { throw "First run data count was: $firstCounts" }
    $mode = Get-Content -LiteralPath (Join-Path $dataDir 'capture_settings.json') -Raw | ConvertFrom-Json
    if ($mode.ui_mode -ne 'desktop_overlay') { throw 'Persisted missing Scaleform mode was not corrected' }

    $bringUp = Invoke-KcdProc -ExePath $exePath -Arguments @('--desktop')
    if ($bringUp.ExitCode -ne 0) { throw "IPC show failed ($($bringUp.ExitCode)): $($bringUp.StdErr)" }
    $window = Wait-Kcd { Get-KcdWindow } 'Desktop window did not become visible'
    $worker = Wait-Kcd {
        Get-KcdProcesses | Where-Object { $_.ParentProcessId -eq $window.Id -and $_.CommandLine -match '--audio-worker' } | Select-Object -First 1
    } 'The GUI audio worker did not start'
    $attachedWorker = Get-Process -Id $worker.ProcessId
    $null = $attachedWorker.Handle
    $extractBefore = @(Get-ExtractionPaths)
    if ($extractBefore.Count -ne 0) { throw 'Onedir created an unexpected temporary extraction.' }

    if (-not [KcdTestWindows]::Close($window.Handle)) { throw 'Cannot send WM_CLOSE to the Desktop window' }
    Assert-CleanExit $gui 'Desktop WM_CLOSE'
    Assert-CleanExit $attachedWorker 'Attached audio worker after WM_CLOSE'
    $extractAfter = @(Get-ExtractionPaths)
    if ($extractAfter.Count -ne 0) { throw 'Onedir left a temporary extraction.' }

    $oldHeartbeat = [IO.File]::GetLastWriteTimeUtc($hbPath)
    Wait-Kcd { [IO.File]::GetLastWriteTimeUtc($hbPath) -gt $oldHeartbeat } 'Supervisor heartbeat stopped after WM_CLOSE' | Out-Null
    [IO.File]::AppendAllText($sfwLog, "[2026-11-25 00:10:00.100] [INFO   ] :: SpeakLog: Localization/dialog/q/test_line_1 key 'test_line_1' volume '100' (speaker 0x00001234)`r`n")
    Wait-Kcd { (Get-Content -LiteralPath (Join-Path $dataDir 'active_records.jsonl') -Raw -ErrorAction SilentlyContinue) -match 'test_line_1' } 'Supervisor did not ingest after Desktop exited' | Out-Null
    $postCloseCounts = & $PythonExe $counts $dbPath
    if ($LASTEXITCODE -ne 0 -or $postCloseCounts -ne '1 0') { throw "Unexpected history after close: $postCloseCounts" }
    $crashPath = Join-Path $dataDir 'crash.log'
    if ((Get-Item -LiteralPath $crashPath).Length) { throw "Unexpected diagnostics after WM_CLOSE: $crashPath" }
    Write-Host 'WM_CLOSE exit=0, attached audio worker exited, Supervisor kept writing'

    $again = Start-Process -FilePath $exePath -ArgumentList '--start-hidden' -PassThru -WindowStyle Normal
    Wait-Kcd { Get-KcdProcesses | Where-Object CommandLine -Match '--audio-worker' | Select-Object -First 1 } 'Desktop did not reopen' | Out-Null
    $showAgain = Invoke-KcdProc -ExePath $exePath -Arguments @('--desktop')
    if ($showAgain.ExitCode -ne 0) { throw "IPC reopen failed: $($showAgain.StdErr)" }
    $window = Wait-Kcd { Get-KcdWindow } 'Reopened Desktop did not become visible'
    $ui = [Windows.Automation.AutomationElement]::FromHandle($window.Handle)
    $hud = Wait-Kcd {
        $ui.FindAll([Windows.Automation.TreeScope]::Descendants, [Windows.Automation.Condition]::TrueCondition) |
            Where-Object { $_.Current.ControlType -eq [Windows.Automation.ControlType]::Button -and $_.Current.Name -match 'HUD' } |
            Select-Object -First 1
    } 'HUD restart button unavailable through Windows UI Automation'
    $hud.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
    $oldGuiId = $window.Id
    Assert-CleanExit $again 'HUD old instance'
    $newWindow = Wait-Kcd { Get-KcdWindow -ExcludeId $oldGuiId } 'HUD did not launch a new GUI process'
    $newParent = Get-Process -Id $newWindow.Id
    # Read the handle while the new parent bootloader is still alive.
    $null = $newParent.Handle
    $exitHud = Invoke-KcdProc -ExePath $exePath -Arguments @('--exit-desktop')
    if ($exitHud.ExitCode -ne 0) { throw "Restarted HUD rejected orderly exit: $($exitHud.StdErr)" }
    Assert-CleanExit $newParent 'HUD replacement IPC exit'
    if ([int](Get-Content -LiteralPath $pidPath -Raw) -ne $supervisorId) { throw 'HUD restart replaced the Supervisor' }
    if (@(Get-ExtractionPaths).Count -ne 0) { throw 'HUD restart left temporary extractions behind' }
    $hudDiagnostics = Get-Content -LiteralPath $crashPath -Raw -Encoding UTF8
    if ($hudDiagnostics) {
        $faults = @([regex]::Matches($hudDiagnostics, 'Windows fatal exception: code (0x[0-9a-f]+)'))
        if (-not $faults.Count -or ($faults | Where-Object { $_.Groups[1].Value -ne '0x8001010d' }) -or
            $hudDiagnostics -match 'Traceback \(most recent call last\)') {
            throw "Unexpected HUD diagnostics: $crashPath"
        }
        Write-Warning "Windows UI Automation reported first-chance COM 0x8001010d. Both GUI processes exited 0. Stack retained in $crashPath"
    }
    Write-Host 'Reopen and real HUD button restart passed (both GUI exits 0)'

    # Verify %TEMP% launch target is rejected by Steam integration
    $tempExe = Join-Path ([IO.Path]::GetTempPath()) "temp_kcdlj_$randTag.exe"
    [IO.File]::WriteAllBytes($tempExe, [byte[]]@(0x4D, 0x5A))
    try {
        $tmpSteamRes = Invoke-KcdProc -ExePath $exePath -Arguments @('--install-helper', '--steam-configure', '--target', $tempExe, '--data-dir', $dataDir, '--steam-path', $fakeSteam)
        $tmpSteamObj = $tmpSteamRes.StdOut | ConvertFrom-Json
        if ($tmpSteamObj.ok -or $tmpSteamObj.reason -ne 'temporary_launch_target') {
            throw "Expected temporary_launch_target rejection, got: $($tmpSteamRes.StdOut)"
        }
    } finally {
        Remove-Item -LiteralPath $tempExe -Force -ErrorAction SilentlyContinue
    }

    Write-Host '=== SCENARIO C: Offline Steam wrapper and hidden Desktop exit ==='
    $wrapperPath = Join-Path $dataDir 'steam_launch_wrapper.cmd'
    $wrapperText = Get-Content -LiteralPath $wrapperPath -Raw -Encoding UTF8
    if ($wrapperText -match '_MEI|Start_KCD2_Language_Journal_Hidden\.vbs' -or -not $wrapperText.Contains($exePath)) {
        throw "Wrapper does not reference the installed EXE: $wrapperText"
    }
    $cmdOut = Join-Path $verifyRoot 'wrapper_game_stdout.txt'
    $cmdErr = Join-Path $verifyRoot 'wrapper_game_stderr.txt'
    $cmdStart = New-Object System.Diagnostics.ProcessStartInfo
    $cmdStart.FileName = "$env:SystemRoot\System32\cmd.exe"
    $cmdStart.Arguments = "/d /c call `"$wrapperPath`" cmd /d /c echo KCD2_LAUNCH_OK > `"$cmdOut`" 2> `"$cmdErr`""
    $cmdStart.UseShellExecute = $false
    $cmdStart.CreateNoWindow = $true
    $wrapperResult = [System.Diagnostics.Process]::Start($cmdStart)
    Assert-CleanExit $wrapperResult 'Steam wrapper game command'
    if ((Get-Content -LiteralPath $cmdOut -Raw) -notmatch 'KCD2_LAUNCH_OK') {
        throw "Wrapper blocked game command. See $cmdOut and $cmdErr."
    }
    Wait-Kcd { Get-KcdProcesses | Where-Object CommandLine -match '--steam-launch' | Select-Object -First 1 } 'Steam wrapper did not start hidden Desktop' | Out-Null
    $steamBootloader = Wait-Kcd {
        Get-KcdProcesses | Where-Object CommandLine -Match '--steam-launch' | Select-Object -First 1
    } 'Steam wrapper did not start the Desktop'
    $parent = Get-Process -Id $steamBootloader.ProcessId
    $null = $parent.Handle
    Wait-Kcd {
        if ($parent.HasExited) { return $true }
        $exitSteamGui = Invoke-KcdProc -ExePath $exePath -Arguments @('--exit-desktop')
        $exitSteamGui.ExitCode -eq 0 -and $parent.WaitForExit(1500)
    } 'Hidden Steam Desktop did not exit through IPC' | Out-Null
    Assert-CleanExit $parent 'Steam-launched Desktop IPC exit'
    if ((Get-Content -LiteralPath $crashPath -Raw -Encoding UTF8) -ne $hudDiagnostics) {
        throw 'Steam startup or close wrote new crash diagnostics'
    }

    Write-Host '=== SCENARIO D: Upgrade preserving DB and Steam integration ==='
    & powershell -NoProfile -ExecutionPolicy Bypass -File $installPs1 `
        -InstallDir $installDir `
        -DesktopDir $desktopDir `
        -StartMenuDir $startMenuDir `
        -GameDir $fakeGame `
        -DataDir $dataDir `
        -SteamPath $fakeSteam `
        -SkipGameComponents `
        -NoPrompt
    if ($LASTEXITCODE -ne 0) { throw "Upgrade install failed: $LASTEXITCODE" }
    $dbCheck2 = & $PythonExe $counts $dbPath
    if ($LASTEXITCODE -ne 0 -or $dbCheck2 -ne '1 0') { throw "Upgrade altered DB events: $dbCheck2" }
    $manifest = Get-Content -LiteralPath (Join-Path $installDir 'install_manifest.json') -Raw | ConvertFrom-Json
    if ($manifest.version -ne $KcdReleaseVersion) { throw "Installed version does not match the bundle: $($manifest.version) / $KcdReleaseVersion" }
    if (@($manifest.game_files).Count -ne 2 -or -not (Get-ChildItem -LiteralPath (Join-Path $dataDir 'install_manifests') -File)) {
        throw 'Upgrade lost installed components or did not save the previous manifest'
    }
    $trackedRuntime = @($manifest.files | Where-Object path -like '_internal/*')
    $actualRuntime = @(Get-ChildItem -LiteralPath $runtimeInstalled -File -Recurse)
    if ($trackedRuntime.Count -ne $actualRuntime.Count) { throw 'Runtime manifest is incomplete' }
    foreach ($entry in $trackedRuntime) {
        $trackedFile = Join-Path $installDir $entry.path
        if (-not (Test-Path -LiteralPath $trackedFile) -or
            (Get-FileHash -LiteralPath $trackedFile).Hash -ne $entry.sha256) {
            throw "Runtime manifest checksum mismatch: $($entry.path)"
        }
    }
    if (@(Get-ExtractionPaths).Count) { throw 'Maintenance did not stop and reclaim the Supervisor' }
    $bridge = Join-Path $fakeGame 'Bin\Win64MasterMasterSteamPGO\KCD2_JournalBridge.asi'
    [IO.File]::WriteAllText($bridge, 'USER_REPLACED_BRIDGE')
    $updateProbe = Invoke-KcdProc -ExePath $exePath -Arguments @('--install-helper', '--deploy-game', '--game-dir', $fakeGame, '--manifest', (Join-Path $installDir 'install_manifest.json'))
    if ($updateProbe.ExitCode -eq 0 -or $updateProbe.StdOut -notmatch 'component_modified_or_unowned') {
        throw "Expected update to preserve the changed bridge: $($updateProbe.StdOut)"
    }
    $scaleformProbe = Invoke-KcdProc -ExePath $exePath -Arguments @('--install-helper', '--deploy-game', '--game-dir', $fakeGame, '--install-scaleform')
    if ($scaleformProbe.ExitCode -eq 0 -or $scaleformProbe.StdOut -notmatch 'scaleform_components_missing') {
        throw "Expected explicit Scaleform refusal: $($scaleformProbe.StdOut)"
    }
    $stUpgRes = Invoke-KcdProc -ExePath $exePath -Arguments @('--install-helper', '--steam-status', '--data-dir', $dataDir, '--steam-path', $fakeSteam)
    $stAfterUpg = $stUpgRes.StdOut | ConvertFrom-Json
    if (-not $stAfterUpg.configured) { throw 'Steam integration lost after upgrade!' }

    Write-Host '=== SCENARIO E: Uninstall (preserve user DB, restore Steam, keep 3rd-party ASI) ==='
    $uninstPs1 = Join-Path $installDir 'uninstall_desktop.ps1'
    $hold = "$fakeVdf.verify"
    Move-Item -LiteralPath $fakeVdf -Destination $hold
    try {
        $failedUninstall = Invoke-KcdProc -ExePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Arguments @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $uninstPs1, '-InstallDir', $installDir, '-SteamPath', $fakeSteam
        )
        if ($failedUninstall.ExitCode -eq 0 -or -not (Test-Path -LiteralPath $exePath)) {
            throw 'Uninstall proceeded despite failed Steam restoration'
        }
    } finally {
        Move-Item -LiteralPath $hold -Destination $fakeVdf
    }
    & powershell -NoProfile -ExecutionPolicy Bypass -File $uninstPs1 `
        -InstallDir $installDir `
        -DesktopDir $desktopDir `
        -StartMenuDir $startMenuDir `
        -DataDir $dataDir `
        -SteamPath $fakeSteam
    if ($LASTEXITCODE -ne 0) { throw "Uninstall failed: $LASTEXITCODE" }

    if (Test-Path -LiteralPath $installDir) { throw 'InstallDir still exists after uninstall' }
    if (Test-Path -LiteralPath (Join-Path $desktopDir 'KCD2 Language Journal.lnk')) { throw 'Desktop shortcut still exists' }
    if (Test-Path -LiteralPath (Join-Path $fakeGame 'Bin\Win64MasterMasterSteamPGO\lj_sfw_flush.asi')) { throw 'lj_sfw_flush.asi not removed' }
    if ((Get-Content -LiteralPath $bridge -Raw) -ne 'USER_REPLACED_BRIDGE') { throw 'Modified bridge was not preserved' }
    if ((Get-Content -LiteralPath $tpDinput -Raw) -ne 'THIRD_PARTY_LOADER_MARKER') { throw 'Third-party dinput8.dll damaged on uninstall!' }
    if ((Get-Content -LiteralPath $tpSfw -Raw) -ne 'THIRD_PARTY_SFW_MARKER') { throw 'Third-party SoundFramework.asi damaged on uninstall!' }
    if (-not (Test-Path -LiteralPath (Join-Path $dataDir 'journal.db'))) { throw 'User journal.db was deleted!' }
    $vdfRestored = Get-Content -LiteralPath $fakeVdf -Raw
    if ($vdfRestored -notmatch '"LaunchOptions"\s+"-devmode -noborder"') { throw "Steam LaunchOptions not restored! VDF:`n$vdfRestored" }

    Write-Host 'PUBLIC_BETA_VERIFICATION_OK (A-E passed with Python excluded from the EXE PATH)'
    $passed = $true
} finally {
    if (-not $passed -and (Test-Path -LiteralPath $exePath)) {
        try {
            . (Join-Path $bundleDir 'maintenance.ps1')
            Stop-KcdJournalForMaintenance $exePath $dataDir $KcdReleaseVersion
        } catch {
            Write-Warning "Isolated verification processes remain: $_"
        }
    }
    $env:PATH = $origPath
    $env:KCDLJ_DATA_DIR = $origData
    $env:KCD2_GAME_DIR = $origGame
    $env:KCDLJ_STRICT_TEST_ISOLATION = $origStrictIsolation
    $env:TEMP = $origTemp
    $env:TMP = $origTmp
    $env:PYINSTALLER_STRICT_UNPACK_MODE = $origStrict
    $verified = [IO.Path]::GetFullPath($verifyRoot)
    $logRoot = [IO.Path]::GetFullPath((Join-Path $root 'logs')) + '\'
    if ($passed -and -not $KeepArtifacts -and $verified.StartsWith($logRoot, [StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $verified -Recurse -Force
    } else {
        Write-Host "Verification files: $verifyRoot"
    }
}
