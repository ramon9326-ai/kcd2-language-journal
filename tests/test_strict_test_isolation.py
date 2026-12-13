from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from profile_db import locate_kcd2_game_dir


@pytest.fixture
def isolated_dir():
    path = ROOT / 'logs' / ('strict_isolation_' + uuid.uuid4().hex)
    path.mkdir(parents=True)
    return path


def test_strict_game_lookup_never_falls_back(monkeypatch, isolated_dir):
    valid = isolated_dir / 'fake_game'
    (valid / 'Localization').mkdir(parents=True)
    monkeypatch.setenv('KCDLJ_STRICT_TEST_ISOLATION', '1')
    monkeypatch.setenv('KCD2_GAME_DIR', str(valid))
    assert locate_kcd2_game_dir() == valid.resolve()
    with pytest.raises(ValueError, match='Invalid test game directory'):
        locate_kcd2_game_dir(isolated_dir / 'missing')
    monkeypatch.delenv('KCD2_GAME_DIR')
    with pytest.raises(ValueError, match='requires an explicit'):
        locate_kcd2_game_dir()


def test_strict_supervisor_and_audio_worker_reject_invalid_game(isolated_dir):
    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    env.update(KCDLJ_STRICT_TEST_ISOLATION='1', KCD2_GAME_DIR=str(isolated_dir / 'missing'),
               KCDLJ_DATA_DIR=str(isolated_dir / 'data'))
    for script, args in [
        (ROOT / 'tools' / 'journal_supervisor.py', ['--data-dir', str(isolated_dir / 'data')]),
        (ROOT / 'tools' / 'audio_worker.py', []),
    ]:
        result = subprocess.run([sys.executable, str(script), *args], input='', text=True,
                                capture_output=True, env=env, timeout=20)
        assert result.returncode != 0, (script, result.stdout, result.stderr)
        assert 'Invalid test game directory' in result.stderr


def test_strict_supervisor_rejects_external_log(isolated_dir):
    game = isolated_dir / 'game'
    (game / 'Localization').mkdir(parents=True)
    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    env.update(KCDLJ_STRICT_TEST_ISOLATION='1', KCD2_GAME_DIR=str(game))
    result = subprocess.run([sys.executable, str(ROOT / 'tools' / 'journal_supervisor.py'),
        '--data-dir', str(isolated_dir / 'data'), '--kcd-log', str(isolated_dir / 'outside' / 'kcd.log')],
        text=True, capture_output=True, env=env, timeout=20)
    assert result.returncode != 0
    assert 'forbids game log outside' in result.stderr



def test_strict_audio_worker_accepts_fake_game(isolated_dir):
    game = isolated_dir / 'game'
    (game / 'Localization').mkdir(parents=True)
    env = os.environ.copy()
    env.update(KCDLJ_STRICT_TEST_ISOLATION='1', KCD2_GAME_DIR=str(game),
               PYTHONIOENCODING='utf-8')
    result = subprocess.run([sys.executable, str(ROOT / 'tools' / 'audio_worker.py')],
                            input='{"command":"quit"}\n', text=True, capture_output=True,
                            env=env, timeout=20)
    assert result.returncode == 0, result.stderr
    assert '"state": "closed"' in result.stdout


def test_strict_installer_detection_only_uses_test_game(monkeypatch, isolated_dir):
    from install_diagnostics import detect_kcd2_installations, validate_kcd2_game_dir
    game = isolated_dir / 'game'
    (game / 'Localization').mkdir(parents=True)
    other = isolated_dir / 'other'
    (other / 'Localization').mkdir(parents=True)
    monkeypatch.setenv('KCDLJ_STRICT_TEST_ISOLATION', '1')
    monkeypatch.setenv('KCD2_GAME_DIR', str(game))
    assert [x['game_dir'] for x in detect_kcd2_installations()] == [str(game.resolve())]
    with pytest.raises(ValueError, match='differs from KCD2_GAME_DIR'):
        validate_kcd2_game_dir(other)
    monkeypatch.setenv('KCD2_GAME_DIR', str(isolated_dir / 'missing'))
    with pytest.raises(ValueError, match='Invalid test game directory'):
        detect_kcd2_installations()
