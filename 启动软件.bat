@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] 正在创建 Python 虚拟环境...
    python -m venv .venv
    if errorlevel 1 (
        echo 创建虚拟环境失败，请确认已安装 Python 3.10+ 并加入 PATH。
        pause
        exit /b 1
    )
)

".venv\Scripts\python.exe" -c "import fastapi, uvicorn, httpx, PIL" 2>nul
if errorlevel 1 (
    echo [2/3] 正在安装依赖包（阿里云 PyPI 镜像）...
    ".venv\Scripts\pip.exe" install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/
    if errorlevel 1 (
        echo 镜像安装失败，尝试默认 PyPI 源...
        ".venv\Scripts\pip.exe" install -r requirements.txt
    )
)

echo [3/3] 启动 OCS 百炼图文题库桌面控制台...
".venv\Scripts\python.exe" run.py
if errorlevel 1 pause
