@echo off
chcp 65001 >nul
title Unregister Artbook and Comic Reader in Windows

echo Removing "Open in Artbook & Comic Reader" context menu entries...

for %%E in (.pdf .cbz .cbr .7z .cb7 .zip) do (
    reg delete "HKCU\Software\Classes\SystemFileAssociations\%%E\shell\ArtbookComicReader" /f >nul 2>&1
)

reg delete "HKCU\Software\Classes\Applications\reader.bat" /f >nul 2>&1

echo [✓] Successfully removed registry associations.
pause
