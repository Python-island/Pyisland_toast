"""多屏幕选择和顶部居中几何计算。

Qt 6 默认启用高 DPI 缩放，因此这里的坐标、宽高都使用逻辑像素，
不要手动乘以 devicePixelRatio。
"""

from __future__ import annotations

from PySide6.QtCore import QRect
from PySide6.QtGui import QCursor, QGuiApplication, QScreen


def choose_screen(mode: str = "cursor") -> QScreen | None:
    """根据策略选择通知出现的屏幕。

    Args:
        mode: ``cursor`` 表示鼠标当前所在屏幕，``primary`` 表示主屏幕。
    """
    app = QGuiApplication.instance()
    if app is None:
        return None

    if mode == "primary":
        return app.primaryScreen()

    screen = app.screenAt(QCursor.pos())
    return screen or app.primaryScreen()


def top_center_rect(
    screen: QScreen,
    width: int,
    height: int,
    top_margin: int = 12,
) -> QRect:
    """返回目标屏幕可用区域顶部居中的窗口矩形。

    使用 availableGeometry 而不是 geometry，任务栏位于顶部时也不会被遮挡。
    """
    area = screen.availableGeometry()

    max_width = max(1, area.width() - top_margin * 2)
    max_height = max(1, area.height() - top_margin * 2)
    clamped_width = min(max(1, width), max_width)
    clamped_height = min(max(1, height), max_height)

    x = area.x() + (area.width() - clamped_width) // 2
    y = area.y() + top_margin

    return QRect(x, y, clamped_width, clamped_height)


def top_right_rect(
    screen: QScreen,
    width: int,
    height: int,
    top_margin: int = 12,
    side_margin: int = 12,
) -> QRect:
    """返回目标屏幕可用区域右上角的窗口矩形。

    限流告示用这个位置：它不占屏幕顶部中间，也就不会挡住通知横幅。
    """
    area = screen.availableGeometry()

    max_width = max(1, area.width() - side_margin * 2)
    max_height = max(1, area.height() - top_margin * 2)
    clamped_width = min(max(1, width), max_width)
    clamped_height = min(max(1, height), max_height)

    x = area.x() + area.width() - side_margin - clamped_width
    y = area.y() + top_margin

    return QRect(x, y, clamped_width, clamped_height)
