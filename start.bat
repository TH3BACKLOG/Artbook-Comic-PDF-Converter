@echo off
chcp 65001 >nul
title Artbook, Comic and Steam Game Studio

cd /d "%~dp0"
if not exist "%~dp0logs" mkdir "%~dp0logs"

set "LOG_FILE=%~dp0logs\error.log"
set "STARTUP_LOG=%~dp0logs\startup.log"

:: Auto-trim oversized error.log (> 10 MB) on fresh launch
if exist "%LOG_FILE%" (
    for %%A in ("%LOG_FILE%") do if %%~zA GTR 10485760 break > "%LOG_FILE%" 2>nul
)

echo ====================================================================== >> "%STARTUP_LOG%"
echo [%DATE% %TIME%] start.bat initiated. >> "%STARTUP_LOG%"

:: 1. Search for working Python
set "PY_CMD="

:: Check C:\Python314\python.exe directly
if exist "C:\Python314\python.exe" (
    "C:\Python314\python.exe" -c "import sys" >nul 2>&1
    if not errorlevel 1 (
        set "PY_CMD=C:\Python314\python.exe"
        goto :FOUND_PYTHON
    )
)

:: Check py launcher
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

:: Check python on PATH
python -c "import sys" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python"
    goto :FOUND_PYTHON
)

:: Check other Python versions in C:\
if exist "C:\Python313\python.exe" set "PY_CMD=C:\Python313\python.exe" & goto :FOUND_PYTHON
if exist "C:\Python312\python.exe" set "PY_CMD=C:\Python312\python.exe" & goto :FOUND_PYTHON
if exist "C:\Python311\python.exe" set "PY_CMD=C:\Python311\python.exe" & goto :FOUND_PYTHON
if exist "C:\Python310\python.exe" set "PY_CMD=C:\Python310\python.exe" & goto :FOUND_PYTHON

:: No Python found
echo [%DATE% %TIME%] ERROR: No working Python executable found on this computer. >> "%LOG_FILE%"
echo [%DATE% %TIME%] ERROR: No working Python executable found on this computer. >> "%STARTUP_LOG%"
echo.
echo ======================================================================
echo  [ERROR] Python is not installed or not working on your system PATH.
echo  Please install Python 3.10+ from https://python.org
echo.
echo  An error log has been written to:
echo  %LOG_FILE%
echo ======================================================================
echo.
pause
exit /b 1

:FOUND_PYTHON
echo [%DATE% %TIME%] Using Python interpreter: %PY_CMD% >> "%STARTUP_LOG%"

:: Check core dependencies
%PY_CMD% -c "import PIL, pypdfium2, img2pdf, send2trash, windnd, py7zr, numpy, cv2" >nul 2>&1
if not errorlevel 1 goto :CHECK_TOOLS

echo [*] Installing missing packages (Pillow, pypdfium2, img2pdf, send2trash, windnd, py7zr, numpy, opencv)...
echo [%DATE% %TIME%] Installing core packages... >> "%STARTUP_LOG%"
%PY_CMD% -m pip install pillow pypdfium2 img2pdf send2trash windnd py7zr numpy opencv-python-headless >> "%STARTUP_LOG%" 2>&1

:: Verify essential core dependencies
%PY_CMD% -c "import PIL, pypdfium2" >nul 2>&1
if not errorlevel 1 goto :CHECK_TOOLS

echo [%DATE% %TIME%] ERROR: Dependencies Pillow or pypdfium2 failed to load. >> "%LOG_FILE%"
echo.
echo ======================================================================
echo  [ERROR] Required packages (Pillow, pypdfium2) failed to load.
echo  Check the error log for details:
echo  %LOG_FILE%
echo ======================================================================
echo.
pause
exit /b 1

:CHECK_TOOLS
:: Auto-provision portable ripping tools (FModel + vgmstream-cli) if missing (e.g. fresh copy/clone on laptop)
set "NEED_TOOLS=0"
if not exist "%~dp0tools\FModel\FModel.exe" set "NEED_TOOLS=1"
if not exist "%~dp0tools\vgmstream\vgmstream-cli.exe" set "NEED_TOOLS=1"
if "%NEED_TOOLS%"=="1" (
    if exist "%~dp0install_tools.py" (
        echo [*] Setting up portable ripping tools - FModel and vgmstream-cli...
        echo [%DATE% %TIME%] Bootstrapping missing portable tools... >> "%STARTUP_LOG%"
        %PY_CMD% "%~dp0install_tools.py" --non-blocking >> "%STARTUP_LOG%" 2>&1
    )
)

:: Expose bundled tools\ folders on PATH for this session (portable across drives/PCs)
if exist "%~dp0tools\vgmstream" set "PATH=%~dp0tools\vgmstream;%PATH%"
if exist "%~dp0tools\FModel" set "PATH=%~dp0tools\FModel;%PATH%"

:LAUNCH_GUI
echo [%DATE% %TIME%] Launching GUI application... >> "%STARTUP_LOG%"
%PY_CMD% "%~dp0gui.py" %* 2>> "%LOG_FILE%"
set "ERR_CODE=%ERRORLEVEL%"

if "%ERR_CODE%"=="0" (
    echo [%DATE% %TIME%] Application closed cleanly. >> "%STARTUP_LOG%"
    exit /b 0
)

echo [%DATE% %TIME%] Application exited with error code %ERR_CODE%. >> "%LOG_FILE%"
echo.
echo ======================================================================
echo  [!] The application encountered an error and closed (Exit Code: %ERR_CODE%).
echo  Details have been logged to:
echo  %LOG_FILE%
echo ======================================================================
echo.
pause
exit /b %ERR_CODE%
