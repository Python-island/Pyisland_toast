"""承载 Vue 通知卡片的顶部透明窗口。"""

from __future__ import annotations

import json
import math
import os

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QGuiApplication, QScreen
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..bridge import ToastBridge
from ..paths import dist_index
from .native_win32 import apply_no_activate
from .screen_utils import choose_screen, top_center_rect

TOP_MARGIN = 12
INITIAL_WIDTH = 600
INITIAL_HEIGHT = 90
MAX_WINDOW_WIDTH = 600
SCREEN_SIDE_MARGIN = 12


class ToastWindow(QWidget):
    """单条通知对应一个顶层窗口，窗口尺寸由 Vue 内容上报后调整。"""

    def __init__(
        self,
        screen_mode: str = "cursor",
        dev: bool | None = None,
        debug_bounds: bool = False,
        parent: QWidget | None = None,
    ):
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        super().__init__(parent, flags)

        self._screen_mode = screen_mode
        self._top_margin = TOP_MARGIN
        self._dev = self._resolve_dev(dev)
        self._debug_bounds = debug_bounds
        self._ready = False
        self._closing = False
        self._pending_payload: str | None = None

        self.setObjectName("ToastIslandWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.resize(INITIAL_WIDTH, INITIAL_HEIGHT)

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(0)

        self.bridge = ToastBridge(self)
        self.bridge.frontendReady.connect(self._on_frontend_ready)
        self.bridge.sizeChanged.connect(self._on_size_changed)
        self.bridge.userCloseRequested.connect(self._on_user_close)
        self.bridge.closeFinishedRequested.connect(self._on_close_finished)

        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self._request_dismiss)

        self._safety_timer = QTimer(self)
        self._safety_timer.setSingleShot(True)
        self._safety_timer.timeout.connect(self.close)

        self.view = None
        self.channel = None
        self._init_webengine()
        self._connect_screen_signals()

    @staticmethod
    def _resolve_dev(dev: bool | None) -> bool:
        if dev is not None:
            return dev
        return os.environ.get("TOAST_DEV", "") == "1"

    def _init_webengine(self) -> None:
        # 延迟导入 WebEngine，避免不使用界面的纯逻辑测试承担 Chromium 初始化成本。
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView

        profile = QWebEngineProfile(self)
        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies
        )
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)

        self.view = QWebEngineView(self)
        self.view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.view.setStyleSheet("background: transparent;")

        page = QWebEnginePage(profile, self.view)
        page.setBackgroundColor(Qt.GlobalColor.transparent)

        settings = page.settings()
        settings.setAttribute(
            settings.WebAttribute.JavascriptCanOpenWindows, False
        )
        settings.setAttribute(settings.WebAttribute.PluginsEnabled, False)
        settings.setAttribute(
            settings.WebAttribute.JavascriptCanAccessClipboard, False
        )

        self.channel = QWebChannel(self)
        self.channel.registerObject("toastBridge", self.bridge)
        page.setWebChannel(self.channel)

        self.view.setPage(page)
        self.layout.addWidget(self.view)
        self._load_frontend()

    def _load_frontend(self) -> None:
        query = "?debugBounds=1" if self._debug_bounds else ""

        if self._dev:
            self.view.setUrl(QUrl(f"http://127.0.0.1:5173/{query}"))
            return

        index_file = dist_index()
        if not index_file.exists():
            # 不在这里自动执行 npm build；开发时可使用 --dev，发布前执行 npm run build。
            print(
                f"[warn] 前端构建产物不存在：{index_file}\n"
                "请先在 frontend 目录执行 npm install && npm run build，"
                "或使用 uv run python -m pyisland_toast --dev。",
                file=__import__("sys").stderr,
            )

        url = QUrl.fromLocalFile(str(index_file))
        if self._debug_bounds:
            url.setQuery("debugBounds=1")
        self.view.setUrl(url)

    def current_screen(self) -> QScreen | None:
        return choose_screen(self._screen_mode)

    def reposition(self) -> None:
        screen = self.current_screen()
        if screen is None:
            return

        rect = top_center_rect(
            screen,
            self.width(),
            self.height(),
            self._top_margin,
        )
        self.setGeometry(rect)

    def present(self, payload: dict, duration_ms: int | None = None) -> None:
        """展示或更新一条通知。M1 每个窗口只承载一条通知。"""
        self._closing = False
        data = dict(payload)
        if duration_ms is not None:
            data["duration"] = duration_ms

        duration = max(1500, int(data.get("duration", 8000)))
        serialized = json.dumps(data, ensure_ascii=False)

        self.show()
        self.reposition()
        self.raise_()

        if self._ready:
            self.bridge.presentRequested.emit(serialized)
        else:
            self._pending_payload = serialized

        self._dismiss_timer.start(duration)
        # 前端动画或 QWebChannel 异常时，保证进程中的演示窗口最终能退出。
        self._safety_timer.start(duration + 3000)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        self.reposition()
        apply_no_activate(int(self.winId()))

    def _on_frontend_ready(self) -> None:
        self._ready = True
        if self._pending_payload is not None:
            payload = self._pending_payload
            self._pending_payload = None
            self.bridge.presentRequested.emit(payload)

    def _on_size_changed(self, width: float, height: float) -> None:
        if self._closing or width <= 0 or height <= 0:
            return

        screen = self.current_screen()
        area = screen.availableGeometry() if screen else None

        max_width = MAX_WINDOW_WIDTH
        max_height = 1200
        if area is not None:
            max_width = min(
                MAX_WINDOW_WIDTH,
                area.width() - SCREEN_SIDE_MARGIN * 2,
            )
            max_height = area.height() - self._top_margin * 2

        new_width = min(math.ceil(width), max_width)
        new_height = min(math.ceil(height), max_height)

        # 空卡片阶段可能只有 padding，不能把原生窗口缩成一个小点。
        if new_width < 80 or new_height < 40:
            return

        if abs(self.width() - new_width) <= 1 and abs(self.height() - new_height) <= 1:
            return

        self.setFixedSize(new_width, new_height)
        self.reposition()

    def _request_dismiss(self) -> None:
        if self._closing:
            return
        self._closing = True
        self.bridge.dismissRequested.emit()

    def _on_user_close(self) -> None:
        self._closing = True
        self._dismiss_timer.stop()

    def _on_close_finished(self) -> None:
        self._dismiss_timer.stop()
        self._safety_timer.stop()
        self.close()

    def _attach_screen(self, screen: QScreen) -> None:
        screen.geometryChanged.connect(self.reposition)
        screen.availableGeometryChanged.connect(self.reposition)

    def _connect_screen_signals(self) -> None:
        app = QGuiApplication.instance()
        if app is None:
            return

        for screen in app.screens():
            self._attach_screen(screen)

        app.screenAdded.connect(self._on_screen_added)
        app.screenRemoved.connect(lambda _screen: self.reposition())
        app.primaryScreenChanged.connect(lambda _screen: self.reposition())

    def _on_screen_added(self, screen: QScreen) -> None:
        self._attach_screen(screen)
        self.reposition()
