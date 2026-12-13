@echo off
call "C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul
"%SHIBOKEN_CMAKE%" -S "%SHIBOKEN_SOURCE%" -B "%SHIBOKEN_BUILD%" -G "NMake Makefiles" -DCMAKE_PREFIX_PATH="%SHIBOKEN_QT_SDK%" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTS=OFF -DCMAKE_POLICY_VERSION_MINIMUM=3.5
if errorlevel 1 exit /b 1
"%SHIBOKEN_CMAKE%" --build "%SHIBOKEN_BUILD%"
exit /b %errorlevel%
