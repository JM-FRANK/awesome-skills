@echo off
if /I "%~1"=="--service" goto service
start "paper2md File Service" cmd /k ""%~f0" --service"
exit /b
:service
cd /d "%~dp0"
python -u windows_service.py --connection connection.json
echo.
echo Service stopped. Temporary files are retained for up to 60 days.
