"""Pyisland Toast 启动入口。

M1 阶段使用内置示例通知验证 Vue 卡片、QWebChannel、尺寸上报和关闭动画。
"""

from __future__ import annotations

import argparse
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from .windows.toast_window import ToastWindow

DEMO_PAYLOAD = {
    "appName": "Pyisland Toast",
    "title": "M1 Vue 通知卡片已接入",
    "body": "窗口宽度会根据标题和正文自动收缩或换行，点击右上角按钮可播放离场动画。",
}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Pyisland Toast")
    parser.add_argument(
        "--screen",
        choices=("cursor", "primary"),
        default="cursor",
        help="通知显示在鼠标所在屏幕还是主屏幕，默认跟随鼠标。",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=12.0,
        help="示例通知自动关闭时间，单位秒，默认 12 秒。",
    )
    parser.add_argument(
        "--dev",
        action="store_true",
        help="加载 Vite 开发服务器 http://127.0.0.1:5173。",
    )
    parser.add_argument(
        "--debug-bounds",
        action="store_true",
        help="在页面边缘显示调试边框，用于观察实际窗口尺寸。",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="自动化检查模式：打印尺寸和屏幕信息，6 秒后退出。",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    qt_argv = sys.argv if argv is None else [sys.argv[0], *argv]
    app = QApplication(qt_argv)
    app.setApplicationName("Pyisland Toast")
    app.setQuitOnLastWindowClosed(True)

    window = ToastWindow(
        screen_mode=args.screen,
        dev=args.dev,
        debug_bounds=args.debug_bounds,
    )

    if args.check:
        window.bridge.sizeChanged.connect(
            lambda width, height: print(f"reported_size={width:.1f}x{height:.1f}")
        )

    window.present(
        DEMO_PAYLOAD,
        duration_ms=max(1500, int(args.duration * 1000)),
    )

    screen = window.current_screen()
    if screen is not None:
        area = screen.availableGeometry()
        geometry = window.geometry()
        print(
            "screen="
            f"{screen.name()} "
            f"available=({area.x()},{area.y()},{area.width()}x{area.height()}) "
            f"window=({geometry.x()},{geometry.y()},"
            f"{geometry.width()}x{geometry.height()})"
        )

    if args.check:
        QTimer.singleShot(6000, app.quit)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
