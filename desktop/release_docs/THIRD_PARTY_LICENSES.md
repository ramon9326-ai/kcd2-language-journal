# Third-party notices · KCD2 Language Journal 0.9.2-beta

The Journal uses locally installed game resources. The game, its localization PAKs, original recordings, and third-party game mods are obtained separately. The archived Windows app contains third-party runtime libraries.

## Game dependencies installed separately

- Ultimate ASI Loader 10.0.4 x64, MIT. [Official releases](https://github.com/ThirteenAG/Ultimate-ASI-Loader/releases)
- KCD2 Sound Framework 1.4.0, MIT. [Official releases](https://github.com/tkhquang/KCD2Tools/releases)

## Windows runtime (`_internal/`)

- **Python 3.14.10** — PSF-2.0 and incorporated component notices (`licenses/CPython-LICENSE.txt`). [CPython source](https://github.com/python/cpython/tree/v3.14.10)
- **Qt 6.12.0** (`Qt6Core.dll`, `Qt6Gui.dll`, `Qt6Network.dll`, `Qt6Widgets.dll`, platform/style plugins) and **PySide6 Essentials 6.12.0 / Shiboken 6.12.0** — available under **LGPL-3.0** (and GPL-3.0) subject to applicable terms (`licenses/Qt-LGPL-3.0.txt`, `licenses/Qt-GPL-3.0.txt`, `licenses/PySide6-Essentials/`, `licenses/shiboken6/`). [Qt licensing](https://doc.qt.io/qt-6.12/licensing.html) · [PySide licensing](https://doc.qt.io/qtforpython-6/licenses.html)
- **Python SoundFile 0.14.0** — BSD-3-Clause (`licenses/soundfile/COPYING`).
- **Custom `libsndfile_x64.dll`** (`_internal/_soundfile_data/libsndfile_x64.dll`, SHA-256 `c9d7690d959db1e626bbf2fd4db8d2a7a5259b414d14891c74ebee7dbfa9fe29`) — **libsndfile 1.2.2** (LGPL-2.1-or-later, `licenses/libsndfile/libsndfile-1.2.2-COPYING.txt`) statically linked with:
  - **libogg 1.3.5** — BSD-3-Clause (`licenses/libsndfile/libogg-1.3.5-COPYING.txt`)
  - **libvorbis 1.3.7** — BSD-3-Clause (`licenses/libsndfile/libvorbis-1.3.7-COPYING.txt`)
  - **opus 1.5.2** — BSD-3-Clause (`licenses/libsndfile/opus-1.5.2-COPYING.txt`, `opus-1.5.2-LICENSE_PLEASE_READ.txt`)
  - **flac 1.4.3** (`libFLAC`) — BSD-3-Clause (`licenses/libsndfile/flac-1.4.3-COPYING.Xiph.txt`)
  - MPEG (`mpg123` / `mp3lame`) is disabled (`-DENABLE_MPEG=OFF`).
- **NumPy 2.5.1** and bundled **OpenBLAS** — BSD-3-Clause and incorporated notices (`licenses/numpy/`).
- **CFFI 2.0.0** (MIT), **PyYAML** (MIT), **typing_extensions** (PSF-2.0) — notices in `licenses/`.
- **PyInstaller 6.22.3** bootloader and runtime hooks — GPL-2.0-or-later with Bootloader Exception (`licenses/PyInstaller/`).
- **System / bundled runtime components**: Microsoft Visual C++ Redistributable DLLs, SQLite, and OpenSSL (`licenses/OpenSSL-LICENSE.txt`).

## Corresponding Source & Compatible Library Replacement

The `licenses/` folder contains upstream license texts, `EXE_INVENTORY.json`, and `CORRESPONDING_SOURCES.md` with exact archive checksums, build instructions, and replacement steps for LGPL-licensed components (Qt 6.12.0, PySide6/Shiboken 6.12.0, and libsndfile 1.2.2 + codecs).

This release uses PyInstaller **onedir** (`_internal/`), allowing users to replace compatible `Qt6*.dll`, `shiboken6.abi3.dll`, and `_soundfile_data/libsndfile_x64.dll` directly. The installer (`maintenance.ps1`) detects and preserves compatible user-replaced LGPL libraries during updates and uninstallation.
