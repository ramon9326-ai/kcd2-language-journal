# Reproducible Shiboken 6.12.0 Build and Replacement Instructions

## Verified Baseline

- **Upstream source**: `pyside-setup-everywhere-src-6.12.0.tar.xz` (`sources/shiboken6`)
- **Toolchain**: MSVC 2019 BuildTools (`vcvars64.bat`, x64), Python 3.14 (limited API), Qt SDK 6.12.0, CMake 4.4.5, NMake
- **Bundled original DLL SHA-256**: `07c318c02be5a3a9f1475f5a2d0cd438f4d4ea3288c28e2e10bc5ebbbec8de86`
- **Local unmodified rebuild SHA-256**: `faa7d58ba2f0c034aadf02339e3215a7de2050d925ba0c49d75f24f911147676`
- **Local modified rebuild (`sbkerrors.cpp`) SHA-256**: `eed914c154fa8d1b26d41fcef4e6d3e947f2f651fc94d70add8454430493dcdb`

## Build Steps (`libshiboken` / `shiboken6.abi3.dll`)

1. Extract `pyside-setup-everywhere-src-6.12.0.tar.xz` to an ASCII-only directory (MSVC/CMake paths without non-ASCII characters).
2. Extract the matching Qt 6.12.0 SDK (`qtbase` MSVC x64) or point `SHIBOKEN_QT_SDK` to your Qt 6.12.0 installation prefix.
3. For building `libshiboken` (`shiboken6.abi3.dll`) without regenerating `Shiboken.pyd` bindings:
   - In `sources/shiboken6/CMakeLists.txt`, comment out `add_subdirectory(shibokenmodule)` if using the existing `Shiboken.pyd`.
4. Configure and build in an x64 Developer Command Prompt. In the extracted corresponding-source archive, the helper is `shiboken/build_shiboken_nmake.bat`. Set `SHIBOKEN_SOURCE` to the extracted `sources\shiboken6`, `SHIBOKEN_BUILD` to a new ASCII-only build directory, `SHIBOKEN_QT_SDK` to the Qt 6.12.0 x64 SDK prefix, and `SHIBOKEN_CMAKE` to `cmake.exe`. Python 3.14 must be available to CMake. Adjust the `vcvars64.bat` path if your MSVC installation differs:
   ```bat
   call "C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul
   cmake -S "%SHIBOKEN_SOURCE%" -B "%SHIBOKEN_BUILD%" -G "NMake Makefiles" ^
     -DCMAKE_PREFIX_PATH="%SHIBOKEN_QT_SDK%" ^
     -DCMAKE_BUILD_TYPE=Release ^
     -DBUILD_TESTS=OFF ^
     -DCMAKE_POLICY_VERSION_MINIMUM=3.5
   cmake --build "%SHIBOKEN_BUILD%"
   ```
5. The built `shiboken6.abi3.dll` is located under `%SHIBOKEN_BUILD%\libshiboken\`.

## Replacing `shiboken6.abi3.dll` in the Installed Onedir Application

1. Close `KCD2 Language Journal` and stop `journal_supervisor` if running.
2. Replace `_internal\shiboken6\shiboken6.abi3.dll` in the installed application directory with your compatible `shiboken6.abi3.dll` (keeping `Shiboken.pyd` if only `libshiboken` was rebuilt).
3. Launch `KCD2LanguageJournalDesktop.exe` and verify the main window opens and exits cleanly via `--exit-desktop` or closing any open startup modal before closing the main window.
4. During future updates or uninstallation, `maintenance.ps1` detects and preserves compatible user-replaced LGPL files under `_internal\shiboken6\shiboken6.abi3.dll` (as well as listed Qt6 DLLs/plugins and `_internal\_soundfile_data\libsndfile_x64.dll`).

## Note on `WM_CLOSE` Test Diagnostic

In `logs/test_shiboken_wmclose.py` and `logs/test_shiboken_wmclose_control.py`, sending `WM_CLOSE` directly to `MainWindow` on a fresh empty `KCDLJ_DATA_DIR` did not exit within 30s for **both** the original and rebuilt DLLs. Diagnostic inspection showed an open `KcdModalDialog` (with an empty window title) on first launch blocking `WM_CLOSE` to the parent `MainWindow`. Closing via IPC (`--exit-desktop`) exited with code `0` on both DLLs.
