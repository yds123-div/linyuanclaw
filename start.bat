@echo off
chcp 65001 >nul
title Lin渊Claw 智能助手 v2

echo ========================================
echo      Lin渊Claw 智能助手 v2 - 液态玻璃版
echo ========================================
echo.

cd /d "%~dp0electron"

echo 正在启动 Electron 独立窗口...
echo.

cmd /c "%~dp0electron\node_modules\.bin\electron.cmd" .
rem 正常退出不暂停（点叉关掉窗口），只有出错时才暂停方便看错误信息
if errorlevel 1 pause
