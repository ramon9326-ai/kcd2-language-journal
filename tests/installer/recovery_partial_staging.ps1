$ErrorActionPreference='Stop'
. (Join-Path (Get-Location) 'desktop\installer\maintenance.ps1')
$root=Join-Path (Get-Location) ('logs\recovery-test-'+[guid]::NewGuid().ToString('N').Substring(0,8));New-Item -ItemType Directory -Path $root | Out-Null
$runtime=Join-Path $root '_internal';$backup=Join-Path $root '_internal.kcdlj-previous';$exe=Join-Path $root 'KCD2LanguageJournalDesktop.exe';$exeBackup="$exe.kcdlj-previous";$manifest=Join-Path $root 'install_manifest.json';$journal=Join-Path $root '.kcdlj-update-transaction.json'
New-Item -ItemType Directory -Path $backup,$runtime | Out-Null
[IO.File]::WriteAllText((Join-Path $backup 'old.dll'),'old runtime');[IO.File]::WriteAllText((Join-Path $runtime 'new.dll'),'new runtime')
[IO.File]::WriteAllText($exeBackup,'old exe');[IO.File]::WriteAllText($exe,'new exe')
$oldHash=(Get-FileHash $exeBackup).Hash.ToLowerInvariant();$newHash=(Get-FileHash $exe).Hash.ToLowerInvariant();$oldTree=@(Get-KcdRuntimeSnapshot $backup);$newTree=@(Get-KcdRuntimeSnapshot $runtime)
$oldManifest=@{app='KCD2 Language Journal Desktop';install_dir=$root;files=@(@{path='_internal/old.dll';sha256=$oldTree[0].sha256},@{path='KCD2LanguageJournalDesktop.exe';sha256=$oldHash})}
$oldBytes=[Text.UTF8Encoding]::new($false).GetBytes(($oldManifest|ConvertTo-Json -Depth 10));$oldManifestHash=Get-KcdBytesSha256 $oldBytes
$newBytes=[Text.UTF8Encoding]::new($false).GetBytes('{"new":true}');[IO.File]::WriteAllBytes($manifest,$newBytes)
$state=@{schema=1;install_dir=$root;phase='prepared';old_manifest_base64=[Convert]::ToBase64String($oldBytes);old_manifest_sha256=$oldManifestHash;new_manifest_sha256=(Get-KcdBytesSha256 $newBytes);old_exe_sha256=$oldHash;new_exe_sha256=$newHash;had_old_runtime=$true;new_files=$newTree}
Write-KcdTransactionJournal $journal $state
$partial=Join-Path $root '_internal.kcdlj-staged';New-Item -ItemType Directory -Path $partial | Out-Null
[IO.File]::WriteAllText((Join-Path $partial 'new.dll'),'partial-copy')
[IO.File]::WriteAllText(($exe+'.kcdlj-staged'),'partial-exe')
# A modified active file must make recovery refuse while preserving all backups.
[IO.File]::AppendAllText((Join-Path $runtime 'new.dll'),'user')
$rejected=$false;try { Invoke-KcdRecoverUpdate $root } catch { $rejected=$true };if (-not $rejected -or -not (Test-Path $backup) -or -not (Test-Path $exeBackup)) {throw 'Modified runtime not preserved'}
[IO.File]::WriteAllText((Join-Path $runtime 'new.dll'),'new runtime')
Invoke-KcdRecoverUpdate $root
if ((Get-FileHash $exe).Hash -ne $oldHash -or (Get-FileHash $manifest).Hash -ne $oldManifestHash -or -not (Test-Path (Join-Path $runtime 'old.dll')) -or (Test-Path $backup) -or (Test-Path $journal)) {throw 'Recovery did not restore old installation'}
Write-Host 'RECOVERY_ROLLBACK_OK'
