@echo off
rem Run python -m qlab with the project's .venv Python when it exists. Usage: scripts\qlab.cmd <command> [args]
setlocal
set "VPY=%~dp0..\.venv\Scripts\python.exe"
if exist "%VPY%" goto venv
where py >nul 2>nul && goto pylauncher
python -m qlab %*
exit /b %ERRORLEVEL%
:pylauncher
py -3 -m qlab %*
exit /b %ERRORLEVEL%
:venv
"%VPY%" -m qlab %*
exit /b %ERRORLEVEL%
