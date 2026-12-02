"""Desktop-style launcher for OCS Bailian Vision server (source & PyInstaller EXE)."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from app import __version__
from app.config import ConfigManager, DEFAULT_DATA_DIR
from app.main import app as fastapi_app


def _ensure_std_streams() -> None:
    """Guard against None stdout/stderr in frozen windowed environments."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _open_app_window(url: str) -> None:
    """Wait until server health endpoint responds, then open Edge/Chrome app window."""
    health_url = f"{url}/api/health"
    for _ in range(40):
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(0.25)

    edge_candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    chrome_candidates = [
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]

    for exe in [*edge_candidates, *chrome_candidates]:
        if exe and os.path.exists(exe):
            try:
                subprocess.Popen([exe, f"--app={url}"])
                return
            except Exception:
                pass

    webbrowser.open(url)


def main() -> None:
    _ensure_std_streams()
    cfg = ConfigManager().get()
    parser = argparse.ArgumentParser(description="OCS 百炼图文题库服务")
    parser.add_argument("--host", default=cfg.host, help="监听地址")
    parser.add_argument("--port", type=int, default=cfg.port, help="监听端口")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="仅启动后端服务，不自动打开桌面窗口",
    )
    args = parser.parse_args()

    url = f"http://127.0.0.1:{args.port}"
    print(f"[OCS 百炼图文题库 v{__version__}] 正在启动服务: {url}")
    print(f"[OCS 百炼图文题库 v{__version__}] 数据目录: {DEFAULT_DATA_DIR}")
    if not args.no_browser:
        threading.Thread(target=_open_app_window, args=(url,), daemon=True).start()

    uvicorn.run(
        fastapi_app,
        host=args.host,
        port=args.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
