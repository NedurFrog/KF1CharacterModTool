@echo off
rem KF Character Tool - opens as its own window (uses pywebview + Windows' built-in WebView2)
cd /d "%~dp0"
python -c "import webview" 2>nul
if errorlevel 1 (
  echo The KF Character Tool window needs the "pywebview" Python package ^(one-time install, about 1 MB^).
  choice /m "Install it now with pip"
  if errorlevel 2 exit /b
  python -m pip install pywebview
  python -c "import webview" 2>nul
  if errorlevel 1 (
    echo.
    echo pywebview could not be installed - see the messages above.
    pause
    exit /b
  )
)
start "" pythonw src\kf_character_tool.py
