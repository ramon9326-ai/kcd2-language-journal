[CmdletBinding()]
param(
    [string]$BuildRoot = '',
    [string]$CMakeExe = '',
    [string]$NinjaExe = '',
    [string]$VcvarsBat = 'C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat',
    [switch]$UpdateBin,
    [switch]$KeepBuildRoot
)
$ErrorActionPreference = 'Stop'

$scriptDir = $PSScriptRoot
$sourcesDir = Join-Path $scriptDir 'sources'

$expectedSources = @{
    'libogg-1.3.5.tar.gz'     = 'f6f1b04cfa4e98b70ffe775d5e302d9c6b98541f05159af6de2d6617817ed7d6'
    'libvorbis-1.3.7.tar.gz'  = '270c76933d0934e42c5ee0a54a36280e2d87af1de3cc3e584806357e237afd13'
    'opus-1.5.2.tar.gz'       = '9480e329e989f70d69886ded470c7f8cfe6c0667cc4196d4837ac9e668fb7404'
    'flac-1.4.3.tar.gz'       = '0a4bb82a30609b606650d538a804a7b40205366ce8fc98871b0ecf3fbb0611ee'
    'libsndfile-1.2.2.tar.gz' = 'ffe12ef8add3eaca876f04087734e6e8e029350082f3251f565fa9da55b52121'
}

foreach ($name in $expectedSources.Keys) {
    $tarPath = Join-Path $sourcesDir $name
    if (-not (Test-Path -LiteralPath $tarPath)) {
        throw "Missing source archive: $tarPath"
    }
    $actual = (Get-FileHash -LiteralPath $tarPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expectedSources[$name]) {
        throw "SHA-256 mismatch for ${name}: expected $($expectedSources[$name]), got $actual"
    }
}
Write-Host "Verified SHA-256 for all 5 source archives."

if (-not (Test-Path -LiteralPath $VcvarsBat)) {
    throw "vcvars64.bat not found: $VcvarsBat"
}

$scratchRef = Join-Path $scriptDir '..\..\logs\shiboken_ascii_scratch.txt'
$scratchDir = if (Test-Path -LiteralPath $scratchRef) { (Get-Content -LiteralPath $scratchRef -Raw).Trim() } else { '' }

if (-not $CMakeExe) {
    $cmd = Get-Command cmake -ErrorAction SilentlyContinue
    if ($cmd) { $CMakeExe = $cmd.Source }
    elseif ($env:KCD_AUDIO_ROOT -and (Test-Path "$($env:KCD_AUDIO_ROOT)\cmake\bin\cmake.exe")) { $CMakeExe = "$($env:KCD_AUDIO_ROOT)\cmake\bin\cmake.exe" }
    elseif ($scratchDir -and (Test-Path "$scratchDir\cmake\bin\cmake.exe")) { $CMakeExe = "$scratchDir\cmake\bin\cmake.exe" }
}
if (-not $NinjaExe) {
    $cmd = Get-Command ninja -ErrorAction SilentlyContinue
    if ($cmd) { $NinjaExe = $cmd.Source }
    elseif ($env:KCD_AUDIO_ROOT -and (Test-Path "$($env:KCD_AUDIO_ROOT)\ninja.exe")) { $NinjaExe = "$($env:KCD_AUDIO_ROOT)\ninja.exe" }
    elseif ($scratchDir -and (Test-Path "$scratchDir\ninja.exe")) { $NinjaExe = "$scratchDir\ninja.exe" }
}
if (-not $CMakeExe -or -not (Test-Path -LiteralPath $CMakeExe)) { throw "cmake.exe not found. Pass -CMakeExe." }
if (-not $NinjaExe -or -not (Test-Path -LiteralPath $NinjaExe)) { throw "ninja.exe not found. Pass -NinjaExe." }

$cleanup = $false
if (-not $BuildRoot) {
    $BuildRoot = Join-Path ([IO.Path]::GetTempPath()) ("kcdlj_sndfile_" + [Guid]::NewGuid().ToString('N').Substring(0, 8))
    $cleanup = -not $KeepBuildRoot
}
$BuildRoot = [IO.Path]::GetFullPath($BuildRoot)
if ($BuildRoot -match '[^\x21-\x7e]') { throw 'BuildRoot must contain only ASCII characters and no spaces; pass -BuildRoot with a suitable path.' }
$srcWork = Join-Path $BuildRoot 'src'
$prefix = Join-Path $BuildRoot 'prefix'
New-Item -ItemType Directory -Path $srcWork, $prefix -Force | Out-Null

try {
    foreach ($name in @('libogg-1.3.5.tar.gz', 'libvorbis-1.3.7.tar.gz', 'opus-1.5.2.tar.gz', 'flac-1.4.3.tar.gz', 'libsndfile-1.2.2.tar.gz')) {
        $tarPath = Join-Path $sourcesDir $name
        & tar -xzf $tarPath -C $srcWork
        if ($LASTEXITCODE -ne 0) { throw "Failed to extract $name" }
    }

    # Normalize directory names (libogg -> ogg, libvorbis -> vorbis) to match CMake paths
    if ((Test-Path "$srcWork\libogg-1.3.5") -and -not (Test-Path "$srcWork\ogg-1.3.5")) {
        Move-Item "$srcWork\libogg-1.3.5" "$srcWork\ogg-1.3.5"
    }
    if ((Test-Path "$srcWork\libvorbis-1.3.7") -and -not (Test-Path "$srcWork\vorbis-1.3.7")) {
        Move-Item "$srcWork\libvorbis-1.3.7" "$srcWork\vorbis-1.3.7"
    }

    $batPath = Join-Path $BuildRoot 'run_build.bat'
    $batContent = @"
@echo off
setlocal
call "$VcvarsBat" >nul
if errorlevel 1 exit /b 100
set "CMAKE=$CMakeExe"
set "NINJA=$NinjaExe"
set "SRC=$srcWork"
set "PREFIX=$prefix"
set "MAPFLAGS=/experimental:deterministic /pathmap:$BuildRoot=KCDLJ_BUILD"
set "COMMON=-G Ninja -DCMAKE_MAKE_PROGRAM=%NINJA% -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DBUILD_TESTING=OFF -DCMAKE_INSTALL_PREFIX=%PREFIX% -DCMAKE_PREFIX_PATH=%PREFIX% -DCMAKE_POLICY_VERSION_MINIMUM=3.5"

"%CMAKE%" -S "%SRC%\ogg-1.3.5" -B "$BuildRoot\build-ogg" %COMMON% "-DCMAKE_C_FLAGS=%MAPFLAGS%" || exit /b 1
"%CMAKE%" --build "$BuildRoot\build-ogg" --parallel 4 --target install || exit /b 2

"%CMAKE%" -S "%SRC%\vorbis-1.3.7" -B "$BuildRoot\build-vorbis" %COMMON% "-DCMAKE_C_FLAGS=%MAPFLAGS%" || exit /b 3
"%CMAKE%" --build "$BuildRoot\build-vorbis" --parallel 4 --target install || exit /b 4

"%CMAKE%" -S "%SRC%\opus-1.5.2" -B "$BuildRoot\build-opus" %COMMON% "-DCMAKE_C_FLAGS=%MAPFLAGS%" -DOPUS_BUILD_PROGRAMS=OFF -DOPUS_BUILD_TESTING=OFF || exit /b 5
"%CMAKE%" --build "$BuildRoot\build-opus" --parallel 4 --target install || exit /b 6

"%CMAKE%" -S "%SRC%\flac-1.4.3" -B "$BuildRoot\build-flac" %COMMON% "-DCMAKE_C_FLAGS=%MAPFLAGS%" -DBUILD_PROGRAMS=OFF -DBUILD_EXAMPLES=OFF -DBUILD_DOCS=OFF -DBUILD_CXXLIBS=OFF -DINSTALL_MANPAGES=OFF || exit /b 7
"%CMAKE%" --build "$BuildRoot\build-flac" --parallel 4 --target install || exit /b 8

"%CMAKE%" -S "%SRC%\libsndfile-1.2.2" -B "$BuildRoot\build-sndfile" -G Ninja -DCMAKE_MAKE_PROGRAM="%NINJA%" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON -DBUILD_TESTING=OFF -DBUILD_PROGRAMS=OFF -DBUILD_EXAMPLES=OFF -DENABLE_MPEG=OFF "-DCMAKE_C_FLAGS=%MAPFLAGS% /DFLAC__NO_DLL" -DCMAKE_SHARED_LINKER_FLAGS=/Brepro -DCMAKE_INSTALL_PREFIX="%PREFIX%" -DCMAKE_PREFIX_PATH="%PREFIX%" -DCMAKE_POLICY_VERSION_MINIMUM=3.5 || exit /b 9
"%CMAKE%" --build "$BuildRoot\build-sndfile" --parallel 4 --target install || exit /b 10
exit /b 0
"@
    [IO.File]::WriteAllText($batPath, $batContent, [Text.ASCIIEncoding]::new())
    & cmd.exe /c "`"$batPath`""
    if ($LASTEXITCODE -ne 0) {
        throw "libsndfile build failed with exit code $LASTEXITCODE"
    }

    $dll = Join-Path $prefix 'bin\sndfile.dll'
    if (-not (Test-Path -LiteralPath $dll)) {
        throw "Built DLL not found: $dll"
    }
    $hash = (Get-FileHash -LiteralPath $dll -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "Built sndfile.dll: $dll"
    Write-Host "SHA-256: $hash"

    if ($UpdateBin) {
        $binDir = Join-Path $scriptDir 'bin'
        New-Item -ItemType Directory -Path $binDir -Force | Out-Null
        Copy-Item -LiteralPath $dll -Destination (Join-Path $binDir 'libsndfile_x64.dll') -Force
        Write-Host "Updated $(Join-Path $binDir 'libsndfile_x64.dll')"
    }
} finally {
    if ($cleanup -and (Test-Path -LiteralPath $BuildRoot)) {
        Remove-Item -LiteralPath $BuildRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
