@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] 正在创建 Python 虚拟环境...
    python -m venv .venv
    if errorlevel 1 exit /b 1
)

echo [2/3] 确认依赖与 PyInstaller...
".venv\Scripts\pip.exe" install -r requirements.txt pyinstaller -i https://mirrors.aliyun.com/pypi/simple/
if errorlevel 1 (
    ".venv\Scripts\pip.exe" install -r requirements.txt pyinstaller
    if errorlevel 1 exit /b 1
)

echo [3/3] 正在打包单文件 EXE...
".venv\Scripts\pyinstaller.exe" --clean --noconfirm build.spec
if errorlevel 1 (
    echo 打包失败！
    pause
    exit /b 1
)

echo 打包完成: dist\OCS-Bailian-Vision-v*.exe
pause
