from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows installer uses PowerShell and Windows file semantics')
@pytest.mark.parametrize('script', [
    'transaction_primitives.ps1',
    'recovery_synthetic.ps1',
    'recovery_interrupted.ps1',
    'recovery_partial_staging.ps1',
    'helper_timeout.ps1',
])
def test_update_recovery_primitives(script):
    env = os.environ.copy()
    env['PSModulePath'] = str(Path(env.get('SYSTEMROOT', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/Modules')
    result = subprocess.run(
        ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
         str(ROOT / 'tests' / 'installer' / script)],
        cwd=ROOT, env=env, capture_output=True, timeout=30,
    )
    assert result.returncode == 0, (result.stdout + result.stderr).decode('utf-8', errors='replace')
