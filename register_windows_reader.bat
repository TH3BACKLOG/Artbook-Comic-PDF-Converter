@echo off
chcp 65001 >nul
title Register Artbook and Comic Reader in Windows

cd /d "%~dp0"
set "READER_BAT=%~dp0reader.bat"

echo ======================================================================
echo   Artbook and Comic Reader - Windows File Integration
echo ======================================================================
echo.
echo Registering "Open in Artbook & Comic Reader" for:
echo   - .pdf (PDF Documents)
echo   - .cbz (Comic Book Zip)
echo   - .cbr (Comic Book RAR)
echo   - .7z  (7-Zip Comic/PDF Archives)
echo   - .zip (Zip Comic/PDF Archives)
echo.

set "CMD_TEXT=\"%READER_BAT%\" \"%%1\""

:: 1. Register Context Menu in SystemFileAssociations
for %%E in (.pdf .cbz .cbr .7z .cb7 .zip) do (
    reg add "HKCU\Software\Classes\SystemFileAssociations\%%E\shell\ArtbookComicReader" /ve /d "📖 Open in Artbook & Comic Reader" /f >nul 2>&1
    reg add "HKCU\Software\Classes\SystemFileAssociations\%%E\shell\ArtbookComicReader\command" /ve /d "%CMD_TEXT%" /f >nul 2>&1
)

:: 2. Register Application in HKCU\Software\Classes\Applications\reader.bat
reg add "HKCU\Software\Classes\Applications\reader.bat" /ve /d "Artbook & Comic Reader" /f >nul 2>&1
reg add "HKCU\Software\Classes\Applications\reader.bat\shell\open" /ve /d "Open in Reader" /f >nul 2>&1
reg add "HKCU\Software\Classes\Applications\reader.bat\shell\open\command" /ve /d "%CMD_TEXT%" /f >nul 2>&1
reg add "HKCU\Software\Classes\Applications\reader.bat\SupportedTypes" /v ".pdf" /t REG_SZ /d "" /f >nul 2>&1
reg add "HKCU\Software\Classes\Applications\reader.bat\SupportedTypes" /v ".cbz" /t REG_SZ /d "" /f >nul 2>&1
reg add "HKCU\Software\Classes\Applications\reader.bat\SupportedTypes" /v ".cbr" /t REG_SZ /d "" /f >nul 2>&1
reg add "HKCU\Software\Classes\Applications\reader.bat\SupportedTypes" /v ".7z" /t REG_SZ /d "" /f >nul 2>&1

echo [✓] SUCCESS! "Open in Artbook & Comic Reader" has been registered!
echo.
echo HOW TO SET AS YOUR DEFAULT PDF VIEWER IN WINDOWS:
echo 1. Right-click any .pdf file in Windows Explorer.
echo 2. Select "Open with" -^> "Choose another app"
echo 3. Select "Artbook & Comic Reader" (or browse to reader.bat)
echo 4. Check the box "Always use this app to open .pdf files"
echo 5. Click OK!
echo.
echo ======================================================================
pause
