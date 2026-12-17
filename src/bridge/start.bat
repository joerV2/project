@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    py -3.12 -m venv .venv
    if errorlevel 1 py -3.13 -m venv .venv
)
if not exist .venv\Scripts\python.exe goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
start "" ".venv\Scripts\pythonw.exe" "%~dp0bridge_gui.py"
exit /b 0
:failed
pause
exit /b 1
