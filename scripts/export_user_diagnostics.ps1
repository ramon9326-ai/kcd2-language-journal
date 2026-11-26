[CmdletBinding()]
param(
    [string]$DataDir = '',
    [string]$InstallDir = '',
    [string]$OutputZip = ''
)
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$argsList = @('-X', 'utf8', (Join-Path $root 'tools\export_diagnostics.py'))
if ($DataDir) { $argsList += @('--data-dir', $DataDir) }
if ($InstallDir) { $argsList += @('--install-dir', $InstallDir) }
if ($OutputZip) { $argsList += @('--output', $OutputZip) }
& python @argsList
exit $LASTEXITCODE
