@echo off
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  py -3 -B -X utf8 server.py --port 0 --open
) else (
  python -B -X utf8 server.py --port 0 --open
)
if errorlevel 1 pause
