@echo off
chcp 65001 >nul 2>&1
title linyuanclaw-v1.0.0 [开发模式]
echo ========================================
echo   linyuanclaw-v1.0.0 开发模式启动
echo ========================================
echo.

set "ROOT_DIR=%~dp0"
set "ELECTRON_DIR=%ROOT_DIR%electron"
set "PYTHON_DIR=%ROOT_DIR%python"
set "VENV_DIR=%PYTHON_DIR%venv"
set "VENV_PYTHON=%VENV_DIR%\Scripts\python.exe"

:: ====== 查找 Python（需要 3.13，因为 .pyd 是 cp313 编译的）======
set "PYTHON_EXE="

:: 1. 优先：便携版 _tools 目录
if exist "%ROOT_DIR%..\_tools\python313\python.exe" (
    set "PYTHON_EXE=%ROOT_DIR%..\_tools\python313\python.exe"
)

:: 2. 当前用户的 workbuddy 托管 Python
if not defined PYTHON_EXE (
    if exist "%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\python.exe" (
        set "PYTHON_EXE=%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\python.exe"
    )
)

:: 3. 系统安装的 Python 3.13（py 启动器）
if not defined PYTHON_EXE (
    for /f "delims=" %%p in ('py -3.13 -c "import sys; print(sys.executable)" 2^>nul') do (
        set "PYTHON_EXE=%%p"
    )
)

:: 4. PATH 中的 python
if not defined PYTHON_EXE (
    for /f "delims=" %%p in ('where python 2^>nul') do (
        set "PYTHON_EXE=%%p"
    )
)

if not defined PYTHON_EXE (
    echo [错误] 未找到 Python 3.13，项目 .pyd 文件需要 cp313 运行时
    echo [提示] 请安装 Python 3.13：
    echo         - 官网下载: https://www.python.org/downloads/release/python-31312/
    echo         - 或放入便携版: ..\_tools\python313\python.exe
    pause
    exit /b 1
)

echo [信息] Python: %PYTHON_EXE%
"%PYTHON_EXE%" --version

:: ====== 验证 Python 版本为 3.13 ======
for /f "tokens=2 delims= " %%v in ('"%PYTHON_EXE%" --version 2^>nul') do set "PY_VER=%%v"
echo %PY_VER% | findstr /R "^3\.13\." >nul 2>&1
if errorlevel 1 (
    echo [警告] 当前 Python 版本为 %PY_VER%，但项目需要 3.13.x（.pyd 文件要求 cp313）
    echo [警告] 继续运行可能会遇到兼容性问题
    echo.
    choice /C YN /M "是否继续"
    if errorlevel 2 exit /b 1
)

:: ====== 检查/创建 Python 虚拟环境 ======
if not exist "%VENV_PYTHON%" (
    echo [提示] 正在创建 Python 3.13 虚拟环境...
    "%PYTHON_EXE%" -m venv "%VENV_DIR%"
    if errorlevel 1 (
        echo [错误] 创建虚拟环境失败
        pause
        exit /b 1
    )
    echo [提示] 正在安装 Python 依赖（首次可能需要几分钟）...
    "%VENV_PYTHON%" -m pip install --upgrade pip
    "%VENV_PYTHON%" -m pip install -r "%PYTHON_DIR%\requirements.txt"
    if errorlevel 1 (
        echo [错误] pip install 失败
        pause
        exit /b 1
    )
    echo.
) else (
    echo [信息] 虚拟环境已就绪: %VENV_DIR%
)

:: ====== 清除旧版本 pyc 缓存（防止 Python 版本不匹配）======
echo [提示] 清除 pyc 缓存...
for /d %%d in (
    "%PYTHON_DIR%\core\__pycache__"
    "%PYTHON_DIR%\__pycache__"
    "%PYTHON_DIR%\ai\__pycache__"
    "%PYTHON_DIR%\detection\__pycache__"
    "%PYTHON_DIR%\rpa\__pycache__"
    "%PYTHON_DIR%\api\__pycache__"
    "%PYTHON_DIR%\utils\__pycache__"
    "%PYTHON_DIR%\ocr\__pycache__"
) do (
    if exist "%%~d" rd /s /q "%%~d" >nul 2>&1
)

:: ====== 查找 Node.js ======
set "NODE_EXE="
set "NPM_CMD="

:: 1. 便携版 _tools 目录
if exist "%ROOT_DIR%..\_tools\nodejs\node.exe" (
    set "NODE_EXE=%ROOT_DIR%..\_tools\nodejs\node.exe"
    set "NPM_CMD=%ROOT_DIR%..\_tools\nodejs\npm.cmd"
)

:: 2. workbuddy 托管 Node
if not defined NODE_EXE (
    for /f "delims=" %%n in ('dir /b /ad /o-n "%USERPROFILE%\.workbuddy\binaries\node\versions\2*" 2^>nul') do (
        if exist "%USERPROFILE%\.workbuddy\binaries\node\versions\%%n\node.exe" (
            set "NODE_EXE=%USERPROFILE%\.workbuddy\binaries\node\versions\%%n\node.exe"
            set "NPM_CMD=%USERPROFILE%\.workbuddy\binaries\node\versions\%%n\npm.cmd"
        )
        if defined NODE_EXE goto :node_found
    )
)
:node_found

:: 3. 系统安装的 Node
if not defined NODE_EXE (
    for /f "delims=" %%n in ('where node 2^>nul') do (
        set "NODE_EXE=%%n"
    )
    for /f "delims=" %%n in ('where npm 2^>nul') do (
        set "NPM_CMD=%%n"
    )
)

if not defined NODE_EXE (
    echo [错误] 未找到 Node.js，Electron 需要 Node.js 运行
    echo [提示] 请安装 Node.js：
    echo         - 官网下载: https://nodejs.org/
    echo         - 或放入便携版: ..\_tools\nodejs\node.exe
    pause
    exit /b 1
)

echo [信息] Node.js: %NODE_EXE%
"%NODE_EXE%" --version

:: 将 Node 所在目录加入 PATH，确保 npm/npx 可用
for %%f in ("%NODE_EXE%") do set "NODE_DIR=%%~dpf"
set "PATH=%NODE_DIR%;%PATH%"

:: ====== 检查 node_modules ======
if not exist "%ELECTRON_DIR%\node_modules\electron" (
    echo [提示] 正在安装前端依赖...
    cd /d "%ELECTRON_DIR%"
    if defined NPM_CMD (
        call "%NPM_CMD%" install
    ) else (
        call npm install
    )
    if errorlevel 1 (
        echo [错误] npm install 失败
        pause
        exit /b 1
    )
    echo.
) else (
    echo [信息] 前端依赖已就绪
)

:: ====== 启动应用 ======
echo.
echo [启动] 启动应用...
echo   (Electron 会自动启动 Python 后端)
echo.

cd /d "%ELECTRON_DIR%"
call npx electron .
