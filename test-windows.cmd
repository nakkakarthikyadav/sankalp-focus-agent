@echo off
setlocal
cd /d "%~dp0"
echo SankalpFocus - Windows check
if /I "%~1"=="--offline" (
  call run-windows.cmd offline
  if errorlevel 1 exit /b 1
  exit /b 0
)
echo The check saves a local summary in SankalpFocus-check.txt. No settings or keys are included.
echo Uses your local .env and a few Sarvam API requests for sample voice, text and demo\Physics.pdf.
echo Checks Telegram without sending messages, starting polling or changing a webhook.
echo No personal files, microphone or window titles are sent.
call run-windows.cmd verify
if errorlevel 1 (
  echo Some checks need attention. Review the messages above. Keep .env private.
  pause
  exit /b 1
)
echo Automated checks passed. Launch run-windows.cmd and send demo\Physics.pdf to your private bot.
pause
