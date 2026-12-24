@echo off
rem Build the Windows exe (Windows only). Double-click this file.
rem Output: dist\iPhoneVideoConverter\ and dist\iPhoneVideoConverter-<version>-windows-x64.zip
setlocal
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"

%PY% -m pip install --upgrade pyinstaller tkinterdnd2 mpv py7zr
if errorlevel 1 goto :fail

%PY% packaging\build_exe.py --smoke-test %*
if errorlevel 1 goto :fail

echo.
echo Done. Opening the dist folder...
start "" "%~dp0dist"
pause
exit /b 0

:fail
echo.
echo Build failed. See the messages above.
pause
exit /b 1
