@echo off
cd /d "%~dp0"
if not exist data mkdir data
if "%TRACKER_PORT%"=="" set TRACKER_PORT=8795
start "Chaos Tracker Server" /min pythonw.exe app.py
timeout /t 2 /nobreak >nul
start "" "http://127.0.0.1:%TRACKER_PORT%/"
