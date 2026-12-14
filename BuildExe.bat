@echo off
setlocal
cd /d "%~dp0"
echo Building KF Character Tool as a standalone program...
echo Python is needed only for this one-time build. The result runs on PCs without Python.
echo.
python -m pip install --upgrade pyinstaller pywebview pillow numpy
if errorlevel 1 goto fail
python -m PyInstaller --noconfirm --clean --windowed --onedir --name KFCharacterTool ^
  --icon "%~dp0icon.ico" --add-data "%~dp0web;web" --add-data "%~dp0assets;assets" ^
  --collect-all webview --distpath "%~dp0App" ^
  --workpath "%TEMP%\KFCharacterTool_build" --specpath "%TEMP%\KFCharacterTool_build" ^
  kf_character_tool.py
if errorlevel 1 goto fail
echo.
echo Done: App\KFCharacterTool\KFCharacterTool.exe
echo Copy or zip the whole App\KFCharacterTool folder to use it on any PC.
explorer "%~dp0App\KFCharacterTool"
pause
exit /b
:fail
echo.
echo Build failed - see the messages above.
pause
