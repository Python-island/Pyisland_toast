"""应用图标：优先使用 ``frontend/public/img`` 里的真实图标文件。

图标文件找不到时返回 ``None``，由调用方决定退回代码绘制还是留空。
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path

from .paths import frontend_dir, project_root

logger = logging.getLogger(__name__)

# 优先 PNG（可以直接当 Data URL 用），其次 ICO。
ICON_NAMES = ("PyislandLogo.png", "PyislandLogo.ico")
# 打包后的产物、源码目录、打包后放在可执行文件旁边的 img 目录。
ICON_SUBDIRS = ("dist/img", "public/img", "img")

_MIME_TYPES = {".png": "image/png", ".ico": "image/x-icon"}


def icon_path() -> Path | None:
    """返回真实图标文件路径；找不到时返回 ``None``。"""
    for root in (frontend_dir(), project_root()):
        for subdir in ICON_SUBDIRS:
            for name in ICON_NAMES:
                candidate = root / subdir / name
                if candidate.is_file():
                    return candidate
    return None


def icon_data_url() -> str | None:
    """把图标文件读成 Data URL；找不到或读取失败时返回 ``None``。"""
    path = icon_path()
    if path is None:
        return None

    try:
        data = path.read_bytes()
    except OSError:
        logger.warning("读取图标文件失败：%s", path, exc_info=True)
        return None

    if not data:
        return None

    mime = _MIME_TYPES.get(path.suffix.lower(), "image/png")
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
