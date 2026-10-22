@echo off
chcp 65001 >nul
:title 打包桌面应用

echo ========================================
echo   打包 Lin渊Claw 智能助手桌面应用
echo ========================================
echo.

cd /d "%~dp0"

:: 检查依赖
if not exist "node_modules" (
    echo 正在安装依赖...
    call npm install
    echo.
)

:: 编译 main.js 字节码 (main.js -> main.jsc，V8 字节码防反编译)
echo 编译 main.js 字节码...
call npx electron compile-bytecode.js
if %errorlevel% neq 0 (
    echo [错误] 字节码编译失败！
    pause
    exit /b 1
)
echo.

:: 打包
echo 开始打包...
echo.

call npx electron-builder --win

if %errorlevel% equ 0 (
    echo.
    echo   生成 app.asar 完整性校验文件...
    C:\Python312\python.exe "%~dp0generate_asar_hash.py"
    echo.
    echo ========================================
    echo   打包完成！
    echo   输出目录: %cd%\dist
    echo ========================================
) else (
    echo.
    echo [错误] 打包失败！
)

echo.
pause
