[CmdletBinding()]
param(
    [string]$OutFile = ''
)

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$toolsDir = Join-Path $root 'tools'

$pyCode = @"
import json, sys
from pathlib import Path
sys.path.insert(0, r'$toolsDir')
from profile_db import backup_user_database
out = Path(r'$OutFile') if r'$OutFile' else None
res = backup_user_database(dest_path=out)
print(json.dumps(res, ensure_ascii=False))
"@

python -X utf8 -c $pyCode
