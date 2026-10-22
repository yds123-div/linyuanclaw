@echo off
chcp 65001 >nul
title Lin渊Claw Build

echo ============================================================
echo   Lin渊Claw v1.0.0 - Secure Build Script
echo   Cython + PyInstaller + Anti-Debug
echo ============================================================
echo.

cd /d "%~dp0"

set PYTHON=%~dp0python\venv\Scripts\python.exe
env\Scripts\python.exe
set PYTHON_DIR=%~dp0python
set ELECTRON_DIR=%~dp0electron

if not exist "%PYTHON%" (
    echo [ERROR] Python venv not found:
    echo         %PYTHON%
    echo.
    echo Run start_dev.bat once to create the venv and install dependencies,
    echo then run this script again.
    pause
    exit /b 1
)

:::: ========== Step 1: Cython + PyInstaller 后端构建 ==========
echo [1/3] Cython compile + PyInstaller packing (backend)...
cd /d "%PYTHON_DIR%"
%PYTHON% build_secure.py
if %errorlevel% neq 0 (
    echo [ERROR] Secure build failed!
    pause
    exit /b 1
)

if not exist "dist\linyuanclaw_backend\main.exe" (
    echo [ERROR] main.exe not found!
    pause
    exit /b 1
)

echo [OK] Secure build done: dist\linyuanclaw_backend\main.exe

echo.
:::: ========== Step 2: check-driver.exe ==========
echo [2/3] Building check-driver.exe...
cd /d "%PYTHON_DIR%\rpa"
%PYTHON% -m PyInstaller check-driver.spec --noconfirm --clean >nul 2>&1
if not exist "dist\check-driver.exe" (
    echo [ERROR] check-driver.exe build failed!
    pause
    exit /b 1
)
echo [OK] check-driver.exe built
echo.

:::: ========== 图标占位（仓库不含品牌图标） ==========
if not exist "%ELECTRON_DIR%\assets\icon.ico" (
    echo [INFO] Icon not found, generating placeholder...
    "%PYTHON%" "%ELECTRON_DIR%\assets\generate_icons.py"
)

:::: ========== Step 3: Electron + NSIS ==========
echo [3/3] electron-builder + NSIS...
cd /d "%ELECTRON_DIR%"

if not exist "node_modules" (
    echo Installing npm dependencies...
    cmd /c "npm install"
)

:::: Use a temp output dir to avoid file lock issues
set BUILD_OUT=%TEMP%\linyuanclaw_build
if exist "%BUILD_OUT%" rd /s /q "%BUILD_OUT%"

cmd /c "npx electron-builder --win --config.directories.output=%BUILD_OUT%"
if %errorlevel% neq 0 (
    echo [ERROR] electron-builder failed!
    pause
    exit /b 1
)

:::: Copy results back
if exist "%ELECTRON_DIR%\dist" rd /s /q "%ELECTRON_DIR%\dist" 2>nul
xcopy /e /i /y "%BUILD_OUT%\*" "%ELECTRON_DIR%\dist\" >nul
rd /s /q "%BUILD_OUT%" 2>nul

:::: ========== Done ==========
echo.
echo ============================================================
echo   BUILD COMPLETE!
echo ============================================================
echo.

echo [Output]:
for %%f in ("%ELECTRON_DIR%\dist\*.exe") do (
    echo   %%f
)

echo.
pause
