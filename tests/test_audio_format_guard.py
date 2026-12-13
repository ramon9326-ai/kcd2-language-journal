from __future__ import annotations

import io
from pathlib import Path
import sys

import numpy as np
import pytest
import soundfile as sf

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
import audio_probe


@pytest.mark.parametrize('payload', [b'RIFF' + b'\0' * 24, b'FORM' + b'\0' * 24, b''])
def test_non_ogg_rejected_before_libsndfile(monkeypatch, payload):
    def unexpected_open(*args, **kwargs):
        raise AssertionError('libsndfile must not receive a non-Ogg payload')
    monkeypatch.setattr(audio_probe.sf, 'SoundFile', unexpected_open)
    with pytest.raises(ValueError, match='not an Ogg container'):
        audio_probe.decode(payload, 0.0)


def test_ogg_vorbis_still_decodes():
    stream = io.BytesIO()
    sf.write(stream, np.zeros(8000, dtype='float32'), 8000, format='OGG', subtype='VORBIS')
    info, wav = audio_probe.decode(stream.getvalue(), 0.0)
    assert info['sample_rate'] == 8000
    assert info['total_frames'] == 8000
    assert wav.startswith(b'RIFF')
