@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install_new_pc.ps1"
if errorlevel 1 (
  echo Installation failed. Check the message above and retry.
) else (
  echo Installation complete. Run start_all.bat when ready.
)
pause
