@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "UV=%USERPROFILE%\.local\bin\uv.exe"
if exist "%UV%" goto run
set "UV="
for /f "delims=" %%i in ('where uv 2^>nul') do if not defined UV set "UV=%%i"
if defined UV goto run

echo Installing uv (Python package manager)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
set "UV=%USERPROFILE%\.local\bin\uv.exe"
if exist "%UV%" goto run
echo [ERROR] uv install failed. See https://docs.astral.sh/uv/
pause
exit /b 1

:run
"%UV%" run --no-project --python 3.12 bots_setup.py
pause
