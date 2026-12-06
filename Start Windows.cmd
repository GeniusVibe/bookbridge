@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe goto missing
.venv\Scripts\python.exe -m bookbridge.server
set "BOOKBRIDGE_EXIT=%ERRORLEVEL%"
pause
exit /b %BOOKBRIDGE_EXIT%
:missing
echo Run Install Windows.cmd first.
pause
exit /b 1
