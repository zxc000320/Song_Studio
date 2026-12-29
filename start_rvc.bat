@echo off
setlocal
cd /d "%~dp0bots\RVC" 2>nul || goto notready
if not exist ".venv\Scripts\python.exe" goto notready
set PYTHONUTF8=1
set GRADIO_ANALYTICS_ENABLED=False
set "NO_PROXY=localhost,127.0.0.1,::1,%NO_PROXY%"
set "PATH=%CD%;%PATH%"

echo Close the ACE-Step Server window first to free GPU memory.
echo RVC opens in the browser: http://localhost:7865
.venv\Scripts\python.exe webui.py
pause
exit /b 0

:notready
echo Not installed yet. Run setup.bat first.
pause
exit /b 1
