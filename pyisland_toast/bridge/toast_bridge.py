"""Python 与 Vue 通知卡片之间的 QWebChannel 桥。"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal, Slot


class ToastBridge(QObject):
    """暴露给前端的对象名为 ``toastBridge``。

    Python -> JavaScript 使用信号；JavaScript -> Python 使用 ``@Slot`` 方法。
    复杂数据统一序列化为 JSON 字符串，避免 QWebChannel 对嵌套字典的转换差异。
    """

    presentRequested = Signal(str)
    dismissRequested = Signal()

    frontendReady = Signal()
    sizeChanged = Signal(float, float)
    userCloseRequested = Signal()
    closeFinishedRequested = Signal()

    @Slot()
    def frontend_ready(self) -> None:
        self.frontendReady.emit()

    @Slot(float, float)
    def report_size(self, width: float, height: float) -> None:
        self.sizeChanged.emit(width, height)

    @Slot()
    def user_close(self) -> None:
        self.userCloseRequested.emit()

    @Slot()
    def close_finished(self) -> None:
        self.closeFinishedRequested.emit()
