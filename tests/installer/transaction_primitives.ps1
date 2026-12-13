$ErrorActionPreference='Stop'
. (Join-Path (Get-Location) 'desktop\installer\maintenance.ps1')
$base=Join-Path (Get-Location) ('logs\transaction-primitives-'+[guid]::NewGuid().ToString('N').Substring(0,8))
$tree=Join-Path $base 'tree'; New-Item -ItemType Directory -Path (Join-Path $tree 'nested') -Force | Out-Null
[IO.File]::WriteAllText((Join-Path $tree 'one.txt'),'one'); [IO.File]::WriteAllText((Join-Path $tree 'nested\two.txt'),'two')
$snapshot=@(Get-KcdRuntimeSnapshot $tree); if ($snapshot.Count -ne 2) {throw 'snapshot count'}
Assert-KcdRuntimeSnapshot $tree $snapshot
[IO.File]::AppendAllText((Join-Path $tree 'one.txt'),'changed')
$rejected=$false; try { Assert-KcdRuntimeSnapshot $tree $snapshot } catch { $rejected=$true }; if (-not $rejected) {throw 'modified file accepted'}
[IO.File]::WriteAllText((Join-Path $tree 'one.txt'),'one')
$rejected=$false; try { Assert-KcdRuntimeSnapshot $tree @($snapshot[0],$snapshot[0]) } catch { $rejected=$true }; if (-not $rejected) {throw 'duplicate accepted'}
$rejected=$false; try { Assert-KcdRuntimeSnapshot $tree @(@{path='../outside';sha256=('a'*64)}) } catch { $rejected=$true }; if (-not $rejected) {throw 'traversal accepted'}
$journal=Join-Path $base '.kcdlj-update-transaction.json'; Write-KcdTransactionJournal $journal @{phase='prepared';files=$snapshot}; Write-KcdTransactionJournal $journal @{phase='committed';files=$snapshot}; $loaded=Get-Content -LiteralPath $journal -Raw -Encoding UTF8 | ConvertFrom-Json
if ($loaded.phase -ne 'committed' -or $loaded.files.Count -ne 2) {throw 'journal replacement failed'}
Write-Host 'TRANSACTION_PRIMITIVES_OK'
# Validate the journal and its embedded prior installation manifest before any recovery.
$previous=@{app='KCD2 Language Journal Desktop';install_dir=$base;files=@(@{path='_internal/one.txt';sha256=$snapshot[0].sha256})}
$bytes=[Text.UTF8Encoding]::new($false).GetBytes(($previous|ConvertTo-Json -Depth 8))
$state=@{schema=1;install_dir=$base;phase='prepared';old_manifest_base64=[Convert]::ToBase64String($bytes);old_manifest_sha256=(Get-KcdBytesSha256 $bytes);old_exe_sha256='';new_exe_sha256=('a'*64);had_old_runtime=$true}
Write-KcdTransactionJournal $journal $state
$parsed=Read-KcdTransactionJournal $base
if ($parsed.validated_old_files.Count -ne 1 -or $parsed.validated_old_files[0].path -ne 'one.txt') {throw 'Prior manifest validation failed'}
$state.old_manifest_sha256=('b'*64);Write-KcdTransactionJournal $journal $state
$rejected=$false;try {Read-KcdTransactionJournal $base | Out-Null} catch {$rejected=$true};if (-not $rejected) {throw 'Altered manifest accepted'}
Write-Host 'TRANSACTION_JOURNAL_VALIDATION_OK'
