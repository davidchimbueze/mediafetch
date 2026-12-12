@echo off
setlocal enabledelayedexpansion
title Building MediaFetch Desktop Installer
echo =======================================================
echo   MediaFetch - Windows Desktop Build & Packaging
echo =======================================================
echo.

cd /d "%~dp0"

set "APP_VERSION=3.0.0"
for /f "delims=" %%v in ('python -c "from core.config import APP_VERSION; print(APP_VERSION)" 2^>nul') do set "APP_VERSION=%%v"

echo [1/3] Packaging Executable (v!APP_VERSION!) via MediaFetch.spec...
python -m PyInstaller MediaFetch.spec --noconfirm --clean

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] PyInstaller build failed! Check errors above.
    pause
    exit /b %ERRORLEVEL%
)

if exist "dist\MediaFetch.exe" (
    copy /Y "dist\MediaFetch.exe" "dist\MediaFetch-Portable.exe" >nul
    echo [OK] Standalone executables ready in dist\
) else (
    echo [ERROR] dist\MediaFetch.exe not found!
    pause
    exit /b 1
)

echo.
echo [2/3] Checking Inno Setup Compiler...
set "ISCC_PATH=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "!ISCC_PATH!" (
    if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" (
        set "ISCC_PATH=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
    ) else if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" (
        set "ISCC_PATH=%ProgramFiles%\Inno Setup 6\ISCC.exe"
    )
)

if exist "!ISCC_PATH!" (
    echo [3/3] Compiling Windows Setup Wizard (.exe)...
    "!ISCC_PATH!" "/DMyAppVersion=!APP_VERSION!" "%~dp0installer.iss"
    if %ERRORLEVEL% EQU 0 (
        echo.
        echo =======================================================
        echo [SUCCESS] Windows Installer Ready:
        echo   dist\MediaFetch-Setup-v!APP_VERSION!.exe
        echo =======================================================
    ) else (
        echo [WARNING] Inno Setup compilation encountered an issue.
    )
) else (
    echo [NOTE] Inno Setup compiler not found. Standalone EXE is ready in dist\
)

echo.
echo Build process finished!
pause
