"""Windows 原生窗口样式补充。"""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

logger = logging.getLogger(__name__)

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080


def apply_no_activate(hwnd: int) -> None:
    """给顶层窗口补充 NOACTIVATE/TOOLWINDOW 扩展样式。

    Qt 的 WindowDoesNotAcceptFocus 和 WA_ShowWithoutActivating 已覆盖大部分场景；
    这里再通过 Win32 扩展样式降低部分应用抢焦点或 Alt+Tab 显示窗口的概率。

    注意：不能添加 WS_EX_TRANSPARENT，否则后续卡片上的按钮也无法点击。
    """
    if sys.platform != "win32" or not hwnd:
        return

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)

        get_long_ptr = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_long_ptr = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)

        get_long_ptr.restype = ctypes.c_ssize_t
        get_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int]

        set_long_ptr.restype = ctypes.c_ssize_t
        set_long_ptr.argtypes = [
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_ssize_t,
        ]

        handle = wintypes.HWND(hwnd)
        existing_style = get_long_ptr(handle, GWL_EXSTYLE)
        new_style = existing_style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        set_long_ptr(handle, GWL_EXSTYLE, new_style)
    except Exception:  # noqa: BLE001 - 原生样式只是增强，失败不应影响窗口显示
        logger.debug("设置 WS_EX_NOACTIVATE 失败", exc_info=True)
