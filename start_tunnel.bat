@echo off
cd /d "%~dp0"
if exist ".tools\cloudflared.exe" (
    ".tools\cloudflared.exe" tunnel --config ".secrets\cloudflared\config.yml" run
) else (
    cloudflared tunnel run basestadium-api
)
pause
