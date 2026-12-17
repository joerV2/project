@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    py -3.12 -m venv .venv
    if errorlevel 1 py -3.13 -m venv .venv
)
if not exist .venv\Scripts\python.exe goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt "pyinstaller>=6.11,<7"
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --windowed --name ConspectToCards-LLMBridge --icon "..\desktop\src-tauri\icons\icon.ico" bridge_gui.py
if errorlevel 1 goto failed
echo Built: dist\ConspectToCards-LLMBridge.exe
pause
exit /b 0
:failed
pause
exit /b 1
