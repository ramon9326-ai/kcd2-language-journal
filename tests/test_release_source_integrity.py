from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sys
import zipfile

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from check_corresponding_sources import check
from check_release_privacy import scan_zip


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_sources_archive_is_checked_against_the_actual_application(tmp_path):
    app = tmp_path / 'app.zip'
    sources = tmp_path / 'release-sources.zip'
    upstream = {f'component{i}.tar.gz': f'source-{i}'.encode() for i in range(8)}
    guide = 'release-sources.zip\n' + ''.join(f'| `x` | `1` | `{name}` | `{_sha(data)}` |\n' for name, data in upstream.items())
    library = b'example DLL'
    sbom = json.dumps({'components': [{'name': 'libsndfile', 'hashes': [{'alg': 'SHA-256', 'content': _sha(library)}]}]}).encode()
    with zipfile.ZipFile(app, 'w') as z:
        z.writestr('app/licenses/CORRESPONDING_SOURCES.md', guide)
        z.writestr('app/licenses/SBOM.json', sbom)
        z.writestr('app/_internal/_soundfile_data/libsndfile_x64.dll', library)
    payload = {'CORRESPONDING_SOURCES.md': guide.encode(), 'licenses/SBOM.json': sbom}
    payload.update({'upstream/' + name: data for name, data in upstream.items()})
    sums = ''.join(f'{_sha(data)}  {name}\n' for name, data in payload.items())
    def write_sources(corrupt=False):
        with zipfile.ZipFile(sources, 'w') as z:
            for name, data in payload.items():
                z.writestr('src/' + name, b'corrupted' if corrupt and name.endswith('component0.tar.gz') else data)
            z.writestr('src/SHA256SUMS.txt', sums)
    write_sources()
    check(app, sources)
    write_sources(corrupt=True)
    with pytest.raises(ValueError, match='checksum mismatch'):
        check(app, sources)


def test_privacy_scanner_checks_nested_zip(tmp_path):
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, 'w') as z:
        z.writestr('module.py', 'example C:\\Users\\PrivateUser\\secret')
    archive = tmp_path / 'bundle.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('runtime/base_library.zip', inner.getvalue())
    assert 'runtime/base_library.zip!module.py' in scan_zip(archive, [b'c:\\users\\privateuser'])
