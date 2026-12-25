@echo off
rem Run directly from a cloned/downloaded repo on Windows:
rem   crypto-radar.cmd scan
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
python -m crypto_radar %*
exit /b %ERRORLEVEL%
