@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 启动 Lin渊Claw 智能助手 Electron 版...
echo.
set ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/
"C:\Program Files\nodejs\node.exe" "C:\Program Files\nodejs\node_modules\npm\bin\npm-cli.js" start
pause
