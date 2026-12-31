"""设置窗口：QWebEngine + Vue 设置页。

窗口实例只创建一次，关闭后隐藏、下次打开继续复用（和通知窗口一样共用应用级
WebEngine profile）。真正的改动逻辑在 :mod:`pyisland_toast.settings_controller`，
这里只负责把前端和外部接起来。
"""

from __future__ import annotations

import logging
import os
import sys

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..bridge import SettingsBridge
from ..icons import icon_path
from ..paths import dist_index
from .webengine_profile import destroy_object, shared_profile

logger = logging.getLogger(__name__)

WINDOW_TITLE = "Pyisland Toast 设置"
BRIDGE_NAME = "settingsBridge"
DEFAULT_WIDTH = 460
DEFAULT_HEIGHT = 440
MIN_WIDTH = 420
MIN_HEIGHT = 400


class SettingsWindow(QWidget):
    """设置窗口；``bridge`` 暴露给外部连接信号。"""

    #: 窗口已经关闭（点“关闭”、右上角 × 或被外部关闭都会触发，只触发一次）。
    closed = Signal()
    #: 窗口被打开或重新显示；外部据此把最新配置推给前端。
    opened = Signal()

    def __init__(
        self,
        *,
        dev: bool | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(DEFAULT_WIDTH, DEFAULT_HEIGHT)
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)

        icon = icon_path()
        if icon is not None:
            self.setWindowIcon(QIcon(str(icon)))

        self._dev = self._resolve_dev(dev)
        self._closed_emitted = False

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(0)

        self.bridge = SettingsBridge(self)

        self.view = None
        self.channel = None
        self._init_webengine()

    @staticmethod
    def _resolve_dev(dev: bool | None) -> bool:
        if dev is not None:
            return dev
        return os.environ.get("TOAST_DEV", "") == "1"

    def _init_webengine(self) -> None:
        # 延迟导入 WebEngine，避免不使用界面的纯逻辑测试承担 Chromium 初始化成本。
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView

        self.view = QWebEngineView(self)

        # 和通知窗口共用同一个 profile：窗口只创建 page，销毁时不会触发 profile 顺序警告。
        page = QWebEnginePage(shared_profile(), self.view)
        settings = page.settings()
        settings.setAttribute(settings.WebAttribute.JavascriptCanOpenWindows, False)
        settings.setAttribute(settings.WebAttribute.PluginsEnabled, False)
        settings.setAttribute(settings.WebAttribute.JavascriptCanAccessClipboard, False)

        self.channel = QWebChannel(self)
        self.channel.registerObject(BRIDGE_NAME, self.bridge)
        page.setWebChannel(self.channel)

        self.view.setPage(page)
        self.layout.addWidget(self.view)
        self._load_frontend()

    def _load_frontend(self) -> None:
        if self._dev:
            self.view.setUrl(QUrl(f"http://127.0.0.1:5173/?view=settings"))
            return

        index_file = dist_index()
        if not index_file.exists():
            print(
                f"[warn] 前端构建产物不存在：{index_file}\n"
                "请先在 frontend 目录执行 npm install && npm run build，"
                "或使用 uv run python -m pyisland_toast --dev。",
                file=sys.stderr,
            )

        url = QUrl.fromLocalFile(str(index_file))
        url.setQuery("view=settings")
        self.view.setUrl(url)

    # ---- 显示与关闭 ----

    def open(self) -> None:
        """显示并置顶；已经显示时只置顶。"""
        self._closed_emitted = False
        if not self.isVisible():
            self._center_on_screen()
            self.show()
        self.raise_()
        self.activateWindow()
        self.opened.emit()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().closeEvent(event)
        if not self._closed_emitted:
            self._closed_emitted = True
            self.closed.emit()

    def shutdown(self) -> None:
        """退出前调用：关闭并立即销毁窗口（连带 page），之后才能释放共享 profile。"""
        try:
            self.close()
        except Exception:  # noqa: BLE001 - 退出阶段不再抛错
            logger.debug("关闭设置窗口失败", exc_info=True)
        destroy_object(self)

    # ---- 内部 ----

    def _center_on_screen(self) -> None:
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        frame = self.frameGeometry()
        frame.moveCenter(area.center())
        self.move(frame.topLeft())
