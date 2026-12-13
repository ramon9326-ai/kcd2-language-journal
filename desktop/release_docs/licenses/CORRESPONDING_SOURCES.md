# Corresponding Source & Library Replacement Guide

KCD2 Language Journal ({{KCDLJ_VERSION}}) is distributed as a PyInstaller **onedir** application so that LGPL-licensed shared libraries (`Qt6*.dll`, `shiboken6.abi3.dll`, `libsndfile_x64.dll`) reside as replaceable DLLs under `_internal/`.

## 1. Distributor-Controlled Corresponding Source Package

The separate source archive `KCD2_Language_Journal_{{KCDLJ_VERSION}}-sources.zip` (built by `desktop/build_corresponding_sources.ps1`) contains the exact pinned upstream source archives and build scripts:

| Component | Version | Archive | SHA-256 |
|---|---|---|---|
| Qt Base | 6.12.0 | `qtbase-everywhere-src-6.12.0.tar.xz` | `a951bd163c7b80fc6b8c88d7668fb56abf91c152373e13c10666763238131307` |
| PySide6 / Shiboken6 | 6.12.0 | `pyside-setup-everywhere-src-6.12.0.tar.xz` | `099c1a597cf33c1b000e11cf68a0b82d216fb802bf81726efc720394f10c7751` |
| python-soundfile | 0.14.0 | `soundfile-0.14.0.tar.gz` | `ba1c1a2d618bca5c406647c83b89f07cc8810fa506a50622a6993ba130c1de11` |
| libsndfile | 1.2.2 | `libsndfile-1.2.2.tar.gz` | `ffe12ef8add3eaca876f04087734e6e8e029350082f3251f565fa9da55b52121` |
| libogg | 1.3.5 | `libogg-1.3.5.tar.gz` | `f6f1b04cfa4e98b70ffe775d5e302d9c6b98541f05159af6de2d6617817ed7d6` |
| libvorbis | 1.3.7 | `libvorbis-1.3.7.tar.gz` | `270c76933d0934e42c5ee0a54a36280e2d87af1de3cc3e584806357e237afd13` |
| opus | 1.5.2 | `opus-1.5.2.tar.gz` | `9480e329e989f70d69886ded470c7f8cfe6c0667cc4196d4837ac9e668fb7404` |
| flac | 1.4.3 | `flac-1.4.3.tar.gz` | `0a4bb82a30609b606650d538a804a7b40205366ce8fc98871b0ecf3fbb0611ee` |

## 2. Rebuilding Components

- **libsndfile + static codecs**: In the extracted sources archive, see `libsndfile/README.md` and run `libsndfile/build_libsndfile.ps1` (MSVC 2019 x64, CMake, Ninja, `-DENABLE_MPEG=OFF`, `-DCMAKE_C_FLAGS=/DFLAC__NO_DLL`, `-DCMAKE_SHARED_LINKER_FLAGS=/Brepro`).
- **Shiboken 6.12.0 (`shiboken6.abi3.dll`)**: In the extracted sources archive, follow `shiboken/README.md` using `pyside-setup-everywhere-src-6.12.0.tar.xz`, MSVC 2019 x64, Python 3.14 limited API, and Qt 6.12.0 SDK.
- **Qt 6.12.0**: Configure and build `qtbase-everywhere-src-6.12.0.tar.xz` with MSVC x64 for Windows.

The Qt and PySide source archives are the matching upstream version; the exact compiler flags and any wheel-specific modifications used for the distributed official wheels have not been independently reconstructed. This limitation should be resolved before asserting exact correspondence.

## 3. Replacing Libraries in an Installed Copy

1. Close `KCD2 Language Journal` and stop `journal_supervisor`.
2. Replace the target library inside the installation directory:
   - Qt6: `_internal\PySide6\Qt6Core.dll`, `Qt6Gui.dll`, `Qt6Network.dll`, `Qt6Widgets.dll`, or `_internal\PySide6\plugins\...`
   - Shiboken: `_internal\shiboken6\shiboken6.abi3.dll`
   - libsndfile: `_internal\_soundfile_data\libsndfile_x64.dll`
3. Start `KCD2LanguageJournalDesktop.exe` (and test audio playback for `libsndfile_x64.dll`).
4. Future updates and uninstallation via `install_desktop.ps1` / `uninstall_desktop.ps1` (`maintenance.ps1`) automatically detect and preserve compatible user-replaced LGPL files.
