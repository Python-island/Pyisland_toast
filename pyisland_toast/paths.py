"""项目路径工具，兼容源码运行和后续打包。"""

from __future__ import annotations

import sys
from pathlib import Path


def project_root() -> Path:
    """返回源码仓库根目录；PyInstaller 打包后返回可执行文件目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def frontend_dir() -> Path:
    return project_root() / "frontend"


def dist_index() -> Path:
    return frontend_dir() / "dist" / "index.html"
