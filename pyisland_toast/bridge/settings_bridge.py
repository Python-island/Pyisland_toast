"""设置窗口与 Vue 设置页之间的 QWebChannel 桥。

只做转发：前端把改动发过来，由 :class:`~pyisland_toast.settings_controller.SettingsController`
应用到策略和窗口管理器；当前配置以 JSON 字符串发回前端，字段名和 ``config.json`` 一致。
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal, Slot


class SettingsBridge(QObject):
    """暴露给前端的对象名为 ``settingsBridge``。"""

    #: Python -> JavaScript：当前配置（JSON 字符串）。
    configLoaded = Signal(str)

    #: 前端挂载完成，可以接收配置了。
    frontendReady = Signal()

    #: JavaScript -> Python：某一项被改动，由外部连接后应用。
    enabledChanged = Signal(bool)
    doNotDisturbChanged = Signal(bool)
    privacyModeChanged = Signal(bool)
    displayScreenChanged = Signal(str)
    #: 前端点了“关闭”。
    closeRequested = Signal()

    @Slot()
    def frontend_ready(self) -> None:
        self.frontendReady.emit()

    @Slot(bool)
    def set_enabled(self, value: bool) -> None:
        self.enabledChanged.emit(bool(value))

    @Slot(bool)
    def set_do_not_disturb(self, value: bool) -> None:
        self.doNotDisturbChanged.emit(bool(value))

    @Slot(bool)
    def set_privacy_mode(self, value: bool) -> None:
        self.privacyModeChanged.emit(bool(value))

    @Slot(str)
    def set_display_screen(self, mode: str) -> None:
        self.displayScreenChanged.emit(str(mode))

    @Slot()
    def request_close(self) -> None:
        self.closeRequested.emit()
