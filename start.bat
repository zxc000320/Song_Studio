@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1

if not exist ".venv\Scripts\pythonw.exe" goto notready
if not exist "bots\ACE-Step\.venv\Scripts\acestep-api.exe" goto notready

rem Start the ACE-Step server only when it is not already running
curl -s -o nul --noproxy "*" --max-time 3 http://127.0.0.1:8001/health
if errorlevel 1 start "ACE-Step Server" /D "%~dp0bots\ACE-Step" cmd /k .venv\Scripts\acestep-api.exe --host 127.0.0.1 --port 8001

rem Start Ollama (lyric partner) when it is not already running
curl -s -o nul --noproxy "*" --max-time 3 http://127.0.0.1:11434/api/version
if errorlevel 1 if exist "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe" start "" "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"

start "" ".venv\Scripts\pythonw.exe" song_client.py
exit /b 0

:notready
echo Not installed yet. Run setup.bat first.
pause
exit /b 1
