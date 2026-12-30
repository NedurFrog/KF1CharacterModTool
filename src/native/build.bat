@echo off
rem Builds assets\kf_dxt.dll (needs Visual Studio with the C++ tools). Only needed after a change to dxt.c.
setlocal
for /f "usebackq delims=" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -property installationPath`) do set "VS=%%i"
if exist "%VS%\VC\Auxiliary\Build\vcvars64.bat" call "%VS%\VC\Auxiliary\Build\vcvars64.bat" >nul
cd /d "%~dp0"
cl /nologo /O2 /fp:fast /MT /LD /W3 dxt.c /Fo"%TEMP%\kf_dxt.obj" /link /MACHINE:X64 /OUT:"..\..\assets\kf_dxt.dll" /IMPLIB:"%TEMP%\kf_dxt.lib" /Brepro
del "%TEMP%\kf_dxt.obj" "%TEMP%\kf_dxt.lib" "%TEMP%\kf_dxt.exp" 2>nul
