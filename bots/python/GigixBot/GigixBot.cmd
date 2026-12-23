@echo off
setlocal
if "%RUMBLE_PYTHON%"=="" set "RUMBLE_PYTHON=python"
"%RUMBLE_PYTHON%" "%~dp0src\GigixBot.py" %*
exit /b %errorlevel%
