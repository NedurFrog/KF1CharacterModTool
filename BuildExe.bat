@echo off
setlocal
cd /d "%~dp0"
echo Building KF Character Tool as a standalone program...
echo Python is needed only for this one-time build. The result runs on PCs without Python.
echo.
python -m pip install --upgrade pyinstaller pywebview pillow
if errorlevel 1 goto fail
python -m PyInstaller --noconfirm --clean --windowed --onedir --name KFCharacterTool ^
  --icon "%~dp0icon.ico" --add-data "%~dp0web;web" --add-data "%~dp0assets;assets" ^
  --collect-all webview ^
  --exclude-module tkinter --exclude-module setuptools --exclude-module pkg_resources ^
  --exclude-module unittest --exclude-module pydoc --exclude-module PIL._avif --exclude-module PIL._webp ^
  --exclude-module PIL._imagingcms --exclude-module PIL._imagingtk --exclude-module PIL.ImageTk --exclude-module numpy ^
  --exclude-module _ssl --exclude-module _hashlib --exclude-module _lzma --exclude-module _bz2 ^
  --paths "%~dp0stubs" --optimize 2 ^
  --distpath "%~dp0App" ^
  --workpath "%TEMP%\KFCharacterTool_build" --specpath "%TEMP%\KFCharacterTool_build" ^
  kf_character_tool.py
if errorlevel 1 goto fail
echo.
echo Done: App\KFCharacterTool\KFCharacterTool.exe
set "D=%~dp0App\KFCharacterTool\_internal"
del /q "%D%\api-ms-win-*.dll" "%D%\ucrtbase.dll" "%D%\webview\lib\pywebview-android.jar" "%D%\pythonnet\runtime\Python.Runtime.xml" 2>nul
rmdir /s /q "%D%\webview\lib\runtimes\win-arm64" 2>nul
rmdir /s /q "%D%\webview\lib\runtimes\win-x86" 2>nul
rmdir /s /q "%D%\clr_loader\ffi\dlls\x86" 2>nul
powershell -NoProfile -Command "Compress-Archive -Force -Path '%~dp0App\KFCharacterTool' -DestinationPath '%~dp0App\KFCharacterTool.zip'; $f=(Get-ChildItem '%~dp0App\KFCharacterTool' -Recurse -File | Measure-Object Length -Sum).Sum/1MB; $z=(Get-Item '%~dp0App\KFCharacterTool.zip').Length/1MB; 'Folder {0:N1} MB, zip {1:N1} MB' -f $f,$z"
echo Share App\KFCharacterTool.zip, or copy the whole App\KFCharacterTool folder to any PC.
explorer "%~dp0App\KFCharacterTool"
pause
exit /b
:fail
echo.
echo Build failed - see the messages above.
pause
