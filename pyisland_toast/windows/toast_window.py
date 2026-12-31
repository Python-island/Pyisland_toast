"""承载 Vue 通知卡片的顶部透明窗口。"""

from __future__ import annotations

import json
import math
import os
import sys

from PySide6.QtCore import (
    QPoint,
    QPropertyAnimation,
    QEasingCurve,
    QTimer,
    QUrl,
    Qt,
    Signal,
)
from PySide6.QtGui import QGuiApplication, QScreen
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..bridge import ToastBridge
from ..paths import dist_index
from .native_win32 import apply_no_activate
from .screen_utils import choose_screen, top_center_rect, top_right_rect
from .webengine_profile import shared_profile

#: 窗口距屏幕可用区域顶部的距离。留出一段，避免压住浏览器、IDE 等软件的工具栏。
TOP_MARGIN = 40
INITIAL_WIDTH = 600
INITIAL_HEIGHT = 90
MAX_WINDOW_WIDTH = 600
SCREEN_SIDE_MARGIN = 12

#: 窗口锚点：``top`` 顶部居中（通知），``top-right`` 右上角（限流告示）。
ANCHOR_TOP = "top"
ANCHOR_TOP_RIGHT = "top-right"

# 前端迟迟不上报尺寸时的兜底显示时间，避免窗口一直不出现。
SHOW_FALLBACK_MS = 1200
# 离场动画没有回调时的强制关闭时间。
DISMISS_SAFETY_MS = 1500
# sticky 通知不做自动关闭，但仍保留一个最终兜底，防止坏窗口永久残留。
STICKY_SAFETY_MS = 5 * 60 * 1000
MOVE_ANIMATION_MS = 180


class ToastWindow(QWidget):
    """屏幕顶部的通知窗口，窗口尺寸由 Vue 内容上报后调整。

    通知窗口整个应用只有一个实例：新通知直接替换窗口里的内容，旧通知立刻消失，
    不会另开窗口往下排。限流告示用 ``anchor="top-right"`` 另开一个右上角窗口，
    这样它不会挡住顶部中间的通知。
    """

    #: 窗口已经关闭（动画结束、兜底关闭都会触发，只触发一次）。
    closed = Signal()
    #: 内容尺寸被应用后的通知，参数为新的窗口宽高。
    contentResized = Signal(int, int)
    #: 卡片上的按钮被点击，参数为 (通知 id, 动作 id)。
    actionTriggered = Signal(str, str)

    def __init__(
        self,
        screen_mode: str = "cursor",
        dev: bool | None = None,
        debug_bounds: bool = False,
        anchor: str = ANCHOR_TOP,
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
        self._anchor = anchor if anchor in (ANCHOR_TOP, ANCHOR_TOP_RIGHT) else ANCHOR_TOP
        self._top_margin = TOP_MARGIN
        self._dev = self._resolve_dev(dev)
        self._debug_bounds = debug_bounds

        self._ready = False
        self._has_size = False
        self._closing = False
        self._closed_emitted = False
        self._pending_payload: str | None = None
        self._pending_show = False
        self._pinned_screen: QScreen | None = None
        self._stack_offset = 0
        self._move_animation: QPropertyAnimation | None = None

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
        self.bridge.userActionRequested.connect(self.actionTriggered)

        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.request_dismiss)

        self._safety_timer = QTimer(self)
        self._safety_timer.setSingleShot(True)
        self._safety_timer.timeout.connect(self.close)

        self._show_fallback_timer = QTimer(self)
        self._show_fallback_timer.setSingleShot(True)
        self._show_fallback_timer.timeout.connect(self._show_window)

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
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView

        self.view = QWebEngineView(self)
        self.view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.view.setStyleSheet("background: transparent;")

        # profile 是应用级共享的（见 webengine_profile.py），窗口只创建 page，
        # 这样窗口销毁时不会再出现“profile 先于 page 释放”的警告。
        page = QWebEnginePage(shared_profile(), self.view)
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
                file=sys.stderr,
            )

        url = QUrl.fromLocalFile(str(index_file))
        if self._debug_bounds:
            url.setQuery("debugBounds=1")
        self.view.setUrl(url)

    # ---- 屏幕与位置 ----

    def current_screen(self) -> QScreen | None:
        """返回窗口所在屏幕：优先使用被固定的屏幕，否则按策略选择。"""
        screen = self._pinned_screen
        if screen is not None:
            try:
                app = QGuiApplication.instance()
                if app is not None and screen in app.screens():
                    return screen
            except RuntimeError:
                # 屏幕被拔掉后 C++ 对象可能已经销毁，降级为按策略选择。
                pass
            self._pinned_screen = None
        return choose_screen(self._screen_mode)

    def set_screen(self, screen: QScreen | None) -> None:
        """固定窗口所在屏幕；传 ``None`` 恢复按策略选择。"""
        self._pinned_screen = screen
        self.reposition()

    def set_screen_mode(self, mode: str) -> None:
        """切换屏幕选择策略（``cursor`` / ``primary``）；已固定的屏幕会被清掉。"""
        self._screen_mode = mode
        self._pinned_screen = None
        self.reposition()

    def set_stack_offset(self, offset: int, animate: bool = False) -> None:
        """设置相对屏幕顶部的堆叠偏移，由 ``ToastManager`` 传入。"""
        offset = max(0, int(offset))
        if offset == self._stack_offset:
            return
        self._stack_offset = offset
        self._apply_position(animate=animate)

    def reposition(self) -> None:
        """立即按当前屏幕和堆叠偏移重新定位。"""
        self._apply_position(animate=False)

    def _target_pos(self) -> QPoint | None:
        screen = self.current_screen()
        if screen is None:
            return None

        top = self._top_margin + self._stack_offset
        if self._anchor == ANCHOR_TOP_RIGHT:
            rect = top_right_rect(
                screen,
                self.width(),
                self.height(),
                top,
                SCREEN_SIDE_MARGIN,
            )
        else:
            rect = top_center_rect(screen, self.width(), self.height(), top)
        return rect.topLeft()

    def _apply_position(self, animate: bool) -> None:
        pos = self._target_pos()
        if pos is None:
            return

        if animate and self.isVisible():
            self._animate_to(pos)
            return

        self._stop_move_animation()
        self.move(pos)

    def _animate_to(self, pos: QPoint) -> None:
        self._stop_move_animation()
        animation = QPropertyAnimation(self, b"pos", self)
        animation.setDuration(MOVE_ANIMATION_MS)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setStartValue(self.pos())
        animation.setEndValue(pos)
        self._move_animation = animation
        animation.start()

    def _stop_move_animation(self) -> None:
        animation = self._move_animation
        if animation is not None:
            animation.stop()
            self._move_animation = None

    # ---- 展示与关闭 ----

    def present(self, payload: dict, duration_ms: int | None = None) -> None:
        """展示或替换窗口里的通知。

        窗口实例会被反复复用：新通知到达时直接替换内容，旧通知立刻消失，
        不会另开窗口往下排；窗口关闭之后也可以再次 ``present`` 重新显示。
        """
        self._closing = False
        # 复用窗口时允许再次发出 closed 信号。
        self._closed_emitted = False
        data = dict(payload)
        if duration_ms is not None:
            data["duration"] = duration_ms

        sticky = bool(data.get("sticky", False))
        duration = max(1500, int(data.get("duration", 8000)))
        serialized = json.dumps(data, ensure_ascii=False)

        if self._ready:
            self.bridge.presentRequested.emit(serialized)
        else:
            self._pending_payload = serialized

        if self._has_size:
            self._show_window()
        else:
            # 前端还没上报过真实尺寸：先不显示，避免出现错误尺寸的方块。
            self._pending_show = True
            self._show_fallback_timer.start(SHOW_FALLBACK_MS)

        if sticky:
            self._dismiss_timer.stop()
            self._safety_timer.start(STICKY_SAFETY_MS)
        else:
            self._dismiss_timer.start(duration)
            # 前端动画或 QWebChannel 异常时，保证窗口最终能退出。
            self._safety_timer.start(duration + 3000)

    def request_dismiss(self) -> None:
        """播放离场动画后关闭；前端不可用时直接关闭。"""
        if self._closing:
            return
        self._closing = True
        self._dismiss_timer.stop()
        self._show_fallback_timer.stop()

        if not self._ready or not self.isVisible():
            self.close()
            return

        self._safety_timer.start(DISMISS_SAFETY_MS)
        self.bridge.dismissRequested.emit()

    def _show_window(self) -> None:
        self._pending_show = False
        self._show_fallback_timer.stop()
        if not self.isVisible():
            self.show()
        self._apply_position(animate=False)
        self.raise_()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        self._apply_position(animate=False)
        apply_no_activate(int(self.winId()))

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().closeEvent(event)
        self._dismiss_timer.stop()
        self._safety_timer.stop()
        self._show_fallback_timer.stop()
        self._stop_move_animation()

        if not self._closed_emitted:
            self._closed_emitted = True
            self.closed.emit()

    # ---- 桥接回调 ----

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

        changed = not (
            abs(self.width() - new_width) <= 1
            and abs(self.height() - new_height) <= 1
        )
        if changed:
            self.setFixedSize(new_width, new_height)

        self._has_size = True
        self._apply_position(animate=False)

        if changed:
            self.contentResized.emit(new_width, new_height)

        if self._pending_show or not self.isVisible():
            self._show_window()

    def _on_user_close(self) -> None:
        self._closing = True
        self._dismiss_timer.stop()
        # 用户点击关闭后由前端播放离场动画；动画没有回调时强制关闭。
        self._safety_timer.start(DISMISS_SAFETY_MS)

    def _on_close_finished(self) -> None:
        # 迟到的离场回调不能把刚替换上来的新通知关掉。
        if not self._closing:
            return
        self._dismiss_timer.stop()
        self._safety_timer.stop()
        self.close()

    # ---- 屏幕变化 ----

    def _attach_screen(self, screen: QScreen) -> None:
        # 用 lambda 包一层，避免 Qt 把 QRect 当成 reposition 的参数传入。
        screen.geometryChanged.connect(lambda _rect: self.reposition())
        screen.availableGeometryChanged.connect(lambda _rect: self.reposition())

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
