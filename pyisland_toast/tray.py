"""系统托盘：暂停/继续监听、权限状态、打开通知设置、退出。

图标用代码绘制，不引入二进制资源文件。
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .controller import (
    STATE_DENIED,
    STATE_ERROR,
    STATE_LISTENING,
    STATE_PAUSED,
    STATE_STARTING,
    STATE_STOPPED,
)

logger = logging.getLogger(__name__)

STATE_TEXTS = {
    STATE_STARTING: "正在启动监听…",
    STATE_LISTENING: "正在监听通知",
    STATE_PAUSED: "已暂停监听",
    STATE_DENIED: "未获得通知读取权限",
    STATE_ERROR: "监听出错",
    STATE_STOPPED: "已停止",
}

# 这些状态下轮询已经停了，菜单应该显示“继续监听”。
RESUMABLE_STATES = frozenset({STATE_PAUSED, STATE_DENIED, STATE_ERROR, STATE_STOPPED})

MESSAGE_TIMEOUT_MS = 4000


def status_text(state: str, detail: str = "") -> str:
    """把状态转换成托盘里显示的文本。"""
    base = STATE_TEXTS.get(state, STATE_TEXTS[STATE_ERROR])
    return f"{base}（{detail}）" if detail else base


def can_pause(state: str) -> bool:
    """当前状态是否允许暂停。"""
    return state not in RESUMABLE_STATES


def build_icon(size: int = 64) -> QIcon:
    """用代码画一个托盘图标：渐变圆角方块 + 白色“通知岛”胶囊。"""
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(0, 0, 0, 0))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)

    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor("#6ea8fe"))
    gradient.setColorAt(1.0, QColor("#7c5cff"))

    margin = size * 0.08
    painter.setBrush(gradient)
    painter.drawRoundedRect(
        margin,
        margin,
        size - margin * 2,
        size - margin * 2,
        size * 0.24,
        size * 0.24,
    )

    painter.setBrush(QColor(255, 255, 255, 235))
    pill_width = size * 0.46
    pill_height = size * 0.16
    painter.drawRoundedRect(
        (size - pill_width) / 2,
        size * 0.42,
        pill_width,
        pill_height,
        pill_height / 2,
        pill_height / 2,
    )
    painter.end()

    return QIcon(pixmap)


class TrayController(QObject):
    """托盘图标与菜单；只负责界面，真正的动作由外部连接信号后执行。"""

    pauseRequested = Signal()
    resumeRequested = Signal()
    checkAccessRequested = Signal()
    openSettingsRequested = Signal()
    quitRequested = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self._state = STATE_STOPPED
        self._tray = QSystemTrayIcon(build_icon(), self)
        self._tray.setToolTip("Pyisland Toast")

        # 菜单没有父对象时不会被 Qt 自动回收，这里必须自己持有引用。
        self._menu = QMenu()
        self._status_action = QAction(status_text(STATE_STOPPED), self._menu)
        self._status_action.setEnabled(False)
        self._menu.addAction(self._status_action)
        self._menu.addSeparator()

        self._toggle_action = QAction("继续监听", self._menu)
        self._toggle_action.triggered.connect(lambda: self._on_toggle())
        self._menu.addAction(self._toggle_action)

        self._check_action = QAction("检查通知权限", self._menu)
        self._check_action.triggered.connect(
            lambda: self.checkAccessRequested.emit()
        )
        self._menu.addAction(self._check_action)

        self._settings_action = QAction("打开 Windows 通知设置", self._menu)
        self._settings_action.triggered.connect(
            lambda: self.openSettingsRequested.emit()
        )
        self._menu.addAction(self._settings_action)

        self._menu.addSeparator()
        self._quit_action = QAction("退出", self._menu)
        self._quit_action.triggered.connect(lambda: self.quitRequested.emit())
        self._menu.addAction(self._quit_action)

        self._tray.setContextMenu(self._menu)

    # ---- 只读状态 ----

    @property
    def state(self) -> str:
        return self._state

    @property
    def status_action_text(self) -> str:
        return self._status_action.text()

    @property
    def toggle_action_text(self) -> str:
        return self._toggle_action.text()

    # ---- 界面更新 ----

    def set_state(self, state: str, detail: str = "") -> None:
        """更新状态文本和“暂停/继续”按钮文案。"""
        self._state = state
        text = status_text(state, detail)
        self._status_action.setText(text)
        self._tray.setToolTip(f"Pyisland Toast\n{text}")
        self._toggle_action.setText("暂停监听" if can_pause(state) else "继续监听")

    def show(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            logger.warning("系统托盘不可用，已跳过托盘图标。")
            return
        self._tray.show()

    def hide(self) -> None:
        self._tray.hide()

    def show_message(self, title: str, message: str) -> None:
        """弹出托盘气泡；托盘不可用或未显示时静默跳过。"""
        if not QSystemTrayIcon.isSystemTrayAvailable() or not self._tray.isVisible():
            return
        self._tray.showMessage(
            title,
            message,
            self._tray.icon(),
            MESSAGE_TIMEOUT_MS,
        )

    # ---- 内部 ----

    def _on_toggle(self) -> None:
        if can_pause(self._state):
            self.pauseRequested.emit()
        else:
            self.resumeRequested.emit()
