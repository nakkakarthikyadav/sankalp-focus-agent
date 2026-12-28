@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".env" (
  copy /Y ".env.example" ".env" >nul
  echo Fill in your own Sarvam key, Telegram token and numeric user ID. Save and close Notepad.
  start /wait "" notepad.exe ".env"
)
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul
  if errorlevel 1 (
    python -m venv .venv
  ) else (
    py -3 -m venv .venv
  )
  if errorlevel 1 goto error
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto error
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
pause
exit /b 1
