@echo off
setlocal
if not exist "%~dp0setup.ps1" (
  echo Right-click the ZIP, choose Extract All, then run Install SIO from the extracted folder.
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
set "result=%errorlevel%"
pause
exit /b %result%
