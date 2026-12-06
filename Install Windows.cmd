@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto system_python
py -3.12 -m venv .venv
if errorlevel 1 goto failed
goto install
:system_python
python -m venv .venv
if errorlevel 1 goto failed
:install
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo Installation complete. Open Start Windows.cmd
pause
exit /b 0
:failed
echo Installation failed. Install Python 3.12 x64 and read docs\TRANSFER-WINDOWS.md
pause
exit /b 1
