@echo off
chcp 65001 >nul
title Steam Library Asset Ripper (Music, Artwork and Spritesheets)

cd /d "%~dp0"
if not exist "%~dp0logs" mkdir "%~dp0logs"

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
:: Auto-provision portable tools (FModel + vgmstream-cli) if missing on a new machine
set "NEED_TOOLS=0"
if not exist "%~dp0tools\FModel\FModel.exe" set "NEED_TOOLS=1"
if not exist "%~dp0tools\vgmstream\vgmstream-cli.exe" set "NEED_TOOLS=1"
if "%NEED_TOOLS%"=="1" (
    if exist "%~dp0install_tools.py" (
        echo [*] Setting up portable ripping tools - FModel and vgmstream-cli...
        %PY_CMD% "%~dp0install_tools.py" --non-blocking
    )
)
if exist "%~dp0tools\vgmstream" set "PATH=%~dp0tools\vgmstream;%PATH%"
if exist "%~dp0tools\FModel" set "PATH=%~dp0tools\FModel;%PATH%"

%PY_CMD% "%~dp0steam_asset_ripper.py" %*
set "ERR_CODE=%ERRORLEVEL%"

echo.
if not "%ERR_CODE%"=="0" (
    echo [!] Steam Asset Ripper exited with code %ERR_CODE%.
    pause
    exit /b %ERR_CODE%
)

if "%~1"=="" pause
exit /b 0
