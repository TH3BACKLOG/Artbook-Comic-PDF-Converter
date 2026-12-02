@echo off
chcp 65001 >nul
title Folder to PDF Converter

cd /d "%~dp0"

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

echo.
echo [ERROR] No working Python 3.10+ interpreter was found on your system.
echo Please install Python 3 from https://python.org
echo.
pause
exit /b 1

:FOUND_PYTHON
:: Run the script, passing any dragged-and-dropped folders (%*)
%PY_CMD% "%~dp0folder_to_pdf.py" %*

echo.
pause
