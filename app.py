#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Minecraft 世界转换器 —— 桌面版入口

双击运行后：在本地启动内置转换服务，并自动打开默认浏览器。
转换全程在本机进行，不依赖任何外部服务器。

打包（PyInstaller）：
  macOS: pyinstaller build_macos.spec  -> dist/Minecraft世界转换器.app
  Windows: pyinstaller build_windows.spec -> dist/Minecraft世界转换器.exe
"""

import os
import socket
import threading
import time
import webbrowser

import converter  # noqa: F401  （显式 import，确保打包时被收集）
from web.server import app  # noqa: E402


def find_free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main():
    host = "127.0.0.1"
    env_port = os.environ.get("CONVERTER_PORT", "").strip()
    port = int(env_port) if env_port.isdigit() else find_free_port()
    url = f"http://{host}:{port}"
    print(f"转换器已启动：{url}")

    def _open_browser():
        time.sleep(1.5)
        try:
            webbrowser.open(url)
        except Exception:
            pass

    threading.Thread(target=_open_browser, daemon=True).start()
    app.run(host=host, port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
