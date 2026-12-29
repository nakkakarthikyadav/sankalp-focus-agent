@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if /I "%~1"=="offline" goto install
if not exist ".env" (
  copy /Y ".env.example" ".env" >nul
  echo Fill in your own Sarvam key, Telegram token and numeric user ID. Save and close Notepad.
  start /wait "" notepad.exe ".env"
)
:install
if not exist ".venv\Scripts\python.exe" (
  python -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
  if not errorlevel 1 (
    python -m venv .venv
  ) else (
    py -3.12 -m venv .venv
    if errorlevel 1 python -m venv .venv
  )
  if errorlevel 1 goto error
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto error
if /I "%~1"=="offline" (
  ".venv\Scripts\python.exe" verify_laptop.py
  if errorlevel 1 exit /b 1
  exit /b 0
)
if /I "%~1"=="verify" (
  ".venv\Scripts\python.exe" verify_laptop.py --live
  if errorlevel 1 exit /b 1
  exit /b 0
)
".venv\Scripts\python.exe" bot.py
if errorlevel 1 goto error
exit /b 0
:error
echo Check the message above, your .env settings and Python installation.
if /I not "%~1"=="offline" pause
exit /b 1
