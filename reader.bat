@echo off
chcp 65001 >nul
title Artbook and Comic Reader

cd /d "%~dp0"
if not exist "%~dp0logs" mkdir "%~dp0logs"

set "LOG_FILE=%~dp0logs\reader_error.log"

:: Locate working Python executable (bypassing WindowsApps stub)
set "PY_CMD="

if exist "C:\Python314\python.exe" (
    "C:\Python314\python.exe" -c "import sys" >nul 2>&1
    if not errorlevel 1 (
        set "PY_CMD=C:\Python314\python.exe"
        goto :FOUND_PYTHON
    )
)

py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=py -3"
    goto :FOUND_PYTHON
)

py -c "import sys" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=py"
    goto :FOUND_PYTHON
)

python -c "import sys" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python"
    goto :FOUND_PYTHON
)

if exist "C:\Python313\python.exe" set "PY_CMD=C:\Python313\python.exe" & goto :FOUND_PYTHON
if exist "C:\Python312\python.exe" set "PY_CMD=C:\Python312\python.exe" & goto :FOUND_PYTHON
if exist "C:\Python311\python.exe" set "PY_CMD=C:\Python311\python.exe" & goto :FOUND_PYTHON
if exist "C:\Python310\python.exe" set "PY_CMD=C:\Python310\python.exe" & goto :FOUND_PYTHON

echo [ERROR] Python 3.10+ was not found on your system.
pause
exit /b 1

:FOUND_PYTHON
:: Launch Comic & Artbook Reader passing all CLI arguments / dragged files
%PY_CMD% "%~dp0reader.py" %*
set "ERR_CODE=%ERRORLEVEL%"

if "%ERR_CODE%"=="0" exit /b 0

:: If error occurred, show error message
echo.
echo [!] Reader exited with code %ERR_CODE%.
pause
exit /b %ERR_CODE%
