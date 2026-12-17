@echo off
rem Drag videos or folders onto this file to convert them (Windows).
rem Double-click it without files to open the window version.
setlocal
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -m iphone_converter %*
if not "%~1"=="" pause
