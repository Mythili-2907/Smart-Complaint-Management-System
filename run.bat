@echo off
cd /d "%~dp0"
echo ==============================================
echo  Smart Complaint Management System
 echo ==============================================
py -c "import flask" >nul 2>&1
if errorlevel 1 (
  echo Flask is not installed. Installing project requirements...
  py -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Could not install requirements. Check your internet connection and Python installation.
    pause
    exit /b 1
  )
)
py app.py
pause
