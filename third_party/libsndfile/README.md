# Custom libsndfile Build (LGPL-2.1 / BSD Codecs)

This directory contains the pinned upstream source archives and build script. In the application package the separately built Windows x64 DLL is installed as `_internal/_soundfile_data/libsndfile_x64.dll`; the corresponding-source archive does not contain that binary.

## Pinned Versions & Source Checksums

| Component | Version | License | Archive | SHA-256 |
|---|---|---|---|---|
| libsndfile | 1.2.2 | LGPL-2.1-or-later | `sources/libsndfile-1.2.2.tar.gz` | `ffe12ef8add3eaca876f04087734e6e8e029350082f3251f565fa9da55b52121` |
| libogg | 1.3.5 | BSD-3-Clause | `sources/libogg-1.3.5.tar.gz` | `f6f1b04cfa4e98b70ffe775d5e302d9c6b98541f05159af6de2d6617817ed7d6` |
| libvorbis | 1.3.7 | BSD-3-Clause | `sources/libvorbis-1.3.7.tar.gz` | `270c76933d0934e42c5ee0a54a36280e2d87af1de3cc3e584806357e237afd13` |
| opus | 1.5.2 | BSD-3-Clause | `sources/opus-1.5.2.tar.gz` | `9480e329e989f70d69886ded470c7f8cfe6c0667cc4196d4837ac9e668fb7404` |
| flac | 1.4.3 | BSD-3-Clause (libFLAC) | `sources/flac-1.4.3.tar.gz` | `0a4bb82a30609b606650d538a804a7b40205366ce8fc98871b0ecf3fbb0611ee` |

## Build Configuration

- **Toolchain**: MSVC 2019 BuildTools (`vcvars64.bat`, x64), CMake 4.4.5, Ninja 1.13.2
- **Build path**: ASCII without spaces; use `-BuildRoot` if the default temporary path does not satisfy this. Compiler `/experimental:deterministic` and `/pathmap` map the build path to `KCDLJ_BUILD` to avoid embedding private paths.
- **Static dependencies**: `ogg-1.3.5`, `vorbis-1.3.7`, `opus-1.5.2`, `flac-1.4.3` built with `-DBUILD_SHARED_LIBS=OFF -DCMAKE_BUILD_TYPE=Release`
- **Shared library**: `libsndfile-1.2.2` built with:
  - `-DBUILD_SHARED_LIBS=ON`
  - `-DENABLE_MPEG=OFF` (no `mpg123` / `mp3lame`)
  - `-DCMAKE_C_FLAGS=/DFLAC__NO_DLL`
  - `-DCMAKE_SHARED_LINKER_FLAGS=/Brepro`
- **No patches**: All five upstream tarballs are compiled unmodified.

## Rebuilding from Clean Environment

```powershell
# From the extracted source package's libsndfile directory:
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_libsndfile.ps1 -UpdateBin
```

`-UpdateBin` writes the newly built DLL to this directory's `bin/libsndfile_x64.dll`. Alternatively use `-KeepBuildRoot` to retain the temporary build tree; without either option, the default temporary build output is removed after its checksum is reported.
