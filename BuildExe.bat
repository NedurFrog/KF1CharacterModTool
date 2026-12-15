@echo off
setlocal
cd /d "%~dp0"
echo Building KF1CharacterModTool as a standalone program...
echo Python is needed only for this one-time build. The result runs on PCs without Python.
echo.
python -m pip install --upgrade pyinstaller pywebview pillow
if errorlevel 1 goto fail
python -m PyInstaller --noconfirm --clean --windowed --onedir --name KF1CharacterModTool ^
  --icon "%~dp0icon.ico" --add-data "%~dp0web;web" --add-data "%~dp0assets;assets" ^
  --collect-all webview ^
  --exclude-module tkinter --exclude-module setuptools --exclude-module pkg_resources ^
  --exclude-module unittest --exclude-module pydoc --exclude-module PIL._avif --exclude-module PIL._webp ^
  --exclude-module PIL._imagingcms --exclude-module PIL._imagingtk --exclude-module PIL.ImageTk --exclude-module numpy ^
  --exclude-module _ssl --exclude-module _hashlib --exclude-module _lzma --exclude-module _bz2 ^
  --paths "%~dp0stubs" --paths "%~dp0src" --optimize 2 ^
  --distpath "%~dp0App" ^
  --workpath "%TEMP%\KF1CharacterModTool_build" --specpath "%TEMP%\KF1CharacterModTool_build" ^
  src\kf_character_tool.py
if errorlevel 1 goto fail
echo.
echo Done: App\KF1CharacterModTool\KF1CharacterModTool.exe
set "D=%~dp0App\KF1CharacterModTool\_internal"
del /q "%D%\api-ms-win-*.dll" "%D%\ucrtbase.dll" "%D%\webview\lib\pywebview-android.jar" "%D%\pythonnet\runtime\Python.Runtime.xml" 2>nul
powershell -NoProfile -Command "Compress-Archive -Force -Path '%~dp0App\KF1CharacterModTool' -DestinationPath '%~dp0App\KF1CharacterModTool.zip'; $f=(Get-ChildItem '%~dp0App\KF1CharacterModTool' -Recurse -File | Measure-Object Length -Sum).Sum/1MB; $z=(Get-Item '%~dp0App\KF1CharacterModTool.zip').Length/1MB; 'Folder {0:N1} MB, zip {1:N1} MB' -f $f,$z"
echo Share App\KF1CharacterModTool.zip, or copy the whole App\KF1CharacterModTool folder to any PC.
explorer "%~dp0App\KF1CharacterModTool"
pause
exit /b
:fail
echo.
echo Build failed - see the messages above.
pause
