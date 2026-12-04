@echo off

cd /d "%~dp0"
start "API Server" cmd /c ""%~dp0start_server.bat""
start "Cloudflare Tunnel" cmd /c ""%~dp0start_tunnel.bat""
