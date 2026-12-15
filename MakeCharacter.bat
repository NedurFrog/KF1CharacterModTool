@echo off
rem Double-click: builds voice .uax, creates <Name>Mod/<Name>ModSP, compiles.
rem Expects the .wav files in E:\Work\3D\KFModding\KF_<Name>\Sounds
cd /d "%~dp0"
set /p NAME=Character name (e.g. Perlica):
echo.
echo 1 = everything (voice + scaffold + compile)
echo 2 = voice .uax only
echo 3 = voice report only (writes nothing)
echo 4 = compile only
set /p MODE=Choose 1-4:
if "%MODE%"=="1" python src\kf_charmod.py all %NAME%
if "%MODE%"=="2" python src\kf_charmod.py voice %NAME%
if "%MODE%"=="3" python src\kf_charmod.py voice %NAME% --dry-run
if "%MODE%"=="4" python src\kf_charmod.py compile %NAME%
echo.
pause
