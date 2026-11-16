@echo off
setlocal
title CWRU Vibration Analyzer
cd /d "%~dp0"

if not exist "vib_tool\server.py" (
  echo [X] vib_tool\server.py not found.
  echo     Keep this .bat in the project root folder.
  pause
  exit /b 1
)

set "PYEXE="
call :probe ".venv\Scripts\python.exe"
call :probe "python"
call :probe "%LOCALAPPDATA%\miniforge3\python.exe"
call :probe "%LOCALAPPDATA%\anaconda3\python.exe"
call :probe "%USERPROFILE%\miniconda3\python.exe"
call :probe "py"

if not defined PYEXE (
  echo [X] No Python found with flask / scipy / numpy installed.
  echo     Install them first:  pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)

echo Interpreter : %PYEXE%
echo Address     : see the line below (default http://127.0.0.1:5175)
echo Close this window to stop the server.
echo.

"%PYEXE%" vib_tool\server.py %*
echo.
echo Server stopped.
pause
exit /b 0

:probe
if defined PYEXE goto :eof
if "%~1"=="" goto :eof
if not exist "%~1" if /i not "%~1"=="python" if /i not "%~1"=="py" goto :eof
"%~1" -c "import flask, scipy, numpy" >nul 2>&1
if errorlevel 1 goto :eof
set "PYEXE=%~1"
goto :eof
