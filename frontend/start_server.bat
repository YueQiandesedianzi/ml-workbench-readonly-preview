@echo off
cd /d "%~dp0"
set "PY=python"
set "PYARG="
where python >nul 2>nul
if errorlevel 1 (
  set "PY=py"
  set "PYARG=-3"
  where py >nul 2>nul
  if errorlevel 1 (
    echo Python 3 was not found. Install Python or activate your virtual environment.
    pause
    exit /b 1
  )
)
set "PORT=8000"
if not "%~1"=="" set "PORT=%~1"
echo Launching read-only ML Workbench on port %PORT%...
start "ML Workbench Readonly Server" /min cmd /k ""%PY%" %PYARG% server.py %PORT%"
timeout /t 2 /nobreak >nul
start "" http://127.0.0.1:%PORT%
echo.
echo Close the minimized "ML Workbench Readonly Server" window to stop.
pause
