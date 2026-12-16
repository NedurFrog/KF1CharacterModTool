@echo off
setlocal
cd /d "%~dp0"
echo Building KF1CMT as a standalone program...
echo Python is needed only for this one-time build. The result runs on PCs without Python.
echo.
python -m pip install --upgrade pyinstaller pywebview pillow
if errorlevel 1 goto fail
python -m PyInstaller --noconfirm --clean --windowed --onedir --name KF1CMT ^
  --icon "%~dp0icon.ico" --add-data "%~dp0web;web" --add-data "%~dp0assets;assets" ^
  --collect-all webview ^
  --exclude-module tkinter --exclude-module setuptools --exclude-module pkg_resources ^
  --exclude-module unittest --exclude-module pydoc --exclude-module PIL._avif --exclude-module PIL._webp ^
  --exclude-module PIL._imagingcms --exclude-module PIL._imagingtk --exclude-module PIL.ImageTk --exclude-module numpy ^
  --exclude-module _ssl --exclude-module _hashlib --exclude-module _lzma --exclude-module _bz2 ^
  --paths "%~dp0stubs" --paths "%~dp0src" --optimize 2 ^
  --distpath "%~dp0App" ^
  --workpath "%TEMP%\KF1CMT_build" --specpath "%TEMP%\KF1CMT_build" ^
  src\kf_character_tool.py
if errorlevel 1 goto fail
echo.
echo Done: App\KF1CMT\KF1CMT.exe
set "D=%~dp0App\KF1CMT\_internal"
del /q "%D%\api-ms-win-*.dll" "%D%\ucrtbase.dll" "%D%\webview\lib\pywebview-android.jar" "%D%\pythonnet\runtime\Python.Runtime.xml" 2>nul
powershell -NoProfile -Command "Compress-Archive -Force -Path '%~dp0App\KF1CMT' -DestinationPath '%~dp0App\KF1CMT.zip'; $f=(Get-ChildItem '%~dp0App\KF1CMT' -Recurse -File | Measure-Object Length -Sum).Sum/1MB; $z=(Get-Item '%~dp0App\KF1CMT.zip').Length/1MB; 'Folder {0:N1} MB, zip {1:N1} MB' -f $f,$z"
echo Share App\KF1CMT.zip, or copy the whole App\KF1CMT folder to any PC.
if not defined KF_NOPAUSE explorer "%~dp0App\KF1CMT"
if not defined KF_NOPAUSE pause
exit /b
:fail
echo.
echo Build failed - see the messages above.
if not defined KF_NOPAUSE pause
