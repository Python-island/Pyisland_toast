"""通知窗口管理：只有一个顶部窗口，新通知立刻顶掉旧通知。

窗口通过 ``window_factory`` 注入，单元测试可以传入不依赖 WebEngine 的假窗口。
窗口实例只创建一次并反复复用：新通知到达时直接替换同一窗口里的内容，
旧通知不会另开窗口往下排，也没有等待队列。

接入 ``NotifyPolicy`` 后，快照里的每条通知会先过一遍策略：免打扰、临时静默和
同来源限流都会在这里拦掉；触发限流时改为弹一条“弹窗次数过多”的告示。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any, Protocol

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QGuiApplication, QScreen

from ..icons import icon_data_url
from ..notifications.dedupe import NotificationTracker, SnapshotDiff
from ..notifications.models import AppInfo, NotificationItem
from ..notify_policy import DECISION_SHOW, MUTE_CHOICES, NotifyPolicy, source_key
from .screen_utils import choose_screen
from .webengine_profile import destroy_object

logger = logging.getLogger(__name__)

#: 限流告示的去重键前缀，后面跟来源标识。
PROMPT_KEY_PREFIX = "prompt:"
PROMPT_APP_ID = "pyisland.toast"
PROMPT_APP_NAME = "Pyisland Toast"
PROMPT_TITLE = "检测到{name}弹窗次数过多"
PROMPT_BODY = "是否要设为短时间不弹出？"

#: 告示按钮：``mute:<分钟数>``。
MUTE_ACTIONS: tuple[tuple[str, str], ...] = tuple(
    (f"mute:{minutes}", label) for minutes, label in MUTE_CHOICES
)


class ManagedWindow(Protocol):
    """``ToastManager`` 依赖的窗口能力。"""

    closed: Any
    contentResized: Any
    actionTriggered: Any

    def present(self, payload: dict, duration_ms: int | None = None) -> None: ...

    def request_dismiss(self) -> None: ...

    def set_stack_offset(self, offset: int, animate: bool = True) -> None: ...

    def set_screen(self, screen: QScreen | None) -> None: ...

    def current_screen(self) -> QScreen | None: ...


class ToastManager(QObject):
    """把通知快照转换成屏幕顶部的单条横幅。

    关闭横幅只隐藏我们自己的窗口，不调用 WinRT 删除接口；
    “隐藏横幅”和“删除系统通知”保持为两个独立动作。
    """

    shown = Signal(str)
    dismissed = Signal(str)
    baselineEstablished = Signal(int)
    #: 卡片上的按钮被点击，参数为 (横幅 key, 动作 id)。
    actionTriggered = Signal(str, str)

    def __init__(
        self,
        window_factory: Callable[[], ManagedWindow],
        *,
        screen_mode: str = "cursor",
        policy: NotifyPolicy | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._window_factory = window_factory
        self._screen_mode = screen_mode
        self._policy = policy
        self._tracker = NotificationTracker()
        self._window: ManagedWindow | None = None
        self._current_key: str | None = None
        self._current_item: NotificationItem | None = None
        self._visible = False
        self._connect_screen_signals()

        if policy is not None:
            policy.burstDetected.connect(self.show_prompt)

    # ---- 只读状态 ----

    @property
    def visible_count(self) -> int:
        return 1 if self._visible else 0

    @property
    def current_key(self) -> str | None:
        """当前窗口里显示的通知 key；没有显示时为 ``None``。"""
        return self._current_key if self._visible else None

    @property
    def current_item(self) -> NotificationItem | None:
        return self._current_item if self._visible else None

    @property
    def has_window(self) -> bool:
        """窗口实例是否已经创建（创建后一直复用）。"""
        return self._window is not None

    @property
    def policy(self) -> NotifyPolicy | None:
        return self._policy

    def visible_keys(self) -> list[str]:
        return [self._current_key] if self._visible and self._current_key else []

    # ---- 快照入口 ----

    def handle_snapshot(self, snapshot: Iterable[NotificationItem]) -> SnapshotDiff:
        """处理一次通知快照：首次只建立基线，之后按差异展示、更新和隐藏。"""
        diff = self._tracker.apply(snapshot)

        if diff.baseline:
            logger.info("已建立通知基线，历史通知不弹出")
            self.baselineEstablished.emit(self._tracker.known_count)
            return diff

        for item in diff.added:
            self._consider(item, count=True)
        for item in diff.updated:
            self._consider(item, count=False)
        for key in diff.removed:
            self.dismiss(key)

        return diff

    def reset_baseline(self) -> None:
        """下次快照重新只建立基线（权限恢复、重新开始监听时使用）。"""
        self._tracker.reset()

    # ---- 单条入口 ----

    def notify(self, item: NotificationItem) -> None:
        """在同一个窗口里展示一条通知。

        同 key 原地更新；新 key 直接顶掉旧通知，旧通知立刻消失。
        告示还在等用户选择时，普通通知不会把它顶掉。

        这个入口不做策略判断，告示卡片也走这里。
        """
        if self._visible and self._current_key == item.key:
            self._current_item = item
            window = self._window
            if window is not None:
                window.present(item.to_payload())
            return

        if (
            self._visible
            and self._current_key is not None
            and _is_prompt_key(self._current_key)
            and not _is_prompt_key(item.key)
        ):
            logger.info("告示仍在等待选择，丢弃来自 %s 的新通知", source_key(item))
            return

        if self._visible and self._current_key is not None:
            replaced = self._current_key
            self._clear_current()
            self.dismissed.emit(replaced)

        self._show(item)

    def show_prompt(self, key: str, name: str, count: int = 0) -> None:
        """弹出“弹窗次数过多”的告示，带 5 分钟 / 半小时 / 一小时 三个按钮。

        同一个来源的告示只会有一条，重复触发时原地更新。
        """
        item = NotificationItem(
            native_id=-1,
            creation_time=datetime.now().astimezone().isoformat(timespec="seconds"),
            app=AppInfo(
                app_id=PROMPT_APP_ID,
                name=PROMPT_APP_NAME,
                icon_data_url=icon_data_url(),
            ),
            title=PROMPT_TITLE.format(name=name),
            body=PROMPT_BODY,
            sticky=True,
            key=f"{PROMPT_KEY_PREFIX}{key}",
            actions=MUTE_ACTIONS,
        )
        self.notify(item)

    def dismiss(self, key: str) -> None:
        """仅隐藏我们的横幅，不删除系统通知。"""
        if not self._visible or self._current_key != key:
            return
        window = self._window
        if window is not None:
            window.request_dismiss()

    def dismiss_all(self) -> None:
        if not self._visible:
            return
        window = self._window
        if window is not None:
            window.request_dismiss()

    def shutdown(self) -> None:
        """退出前调用：关闭并销毁窗口（连带 page），之后才能释放共享 profile。"""
        window = self._window
        self._window = None
        self._clear_current()

        if window is None:
            return

        try:
            window.closed.disconnect(self._on_window_closed)
        except Exception:  # noqa: BLE001 - 窗口可能已经销毁
            pass

        close = getattr(window, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001 - 退出阶段不再抛错
                logger.debug("关闭窗口失败", exc_info=True)

        destroy_object(window)

    # ---- 内部 ----

    def _consider(self, item: NotificationItem, *, count: bool) -> None:
        """按策略决定这条通知要不要弹。"""
        policy = self._policy
        if policy is None:
            self.notify(item)
            return

        if policy.decide(item, count=count) == DECISION_SHOW:
            self.notify(item)
        # 被拦下的通知直接丢弃：单窗口没有队列，也不补弹。

    def _ensure_window(self) -> ManagedWindow:
        window = self._window
        if window is not None:
            return window

        window = self._window_factory()
        self._window = window
        window.closed.connect(self._on_window_closed)
        window.contentResized.connect(lambda _width, _height: self._apply_offset())

        action_signal = getattr(window, "actionTriggered", None)
        if action_signal is not None:
            action_signal.connect(self._on_action)

        window.set_screen(window.current_screen())
        self._apply_offset()
        return window

    def _show(self, item: NotificationItem) -> None:
        window = self._ensure_window()
        self._current_key = item.key
        self._current_item = item
        self._visible = True

        window.present(item.to_payload())
        self.shown.emit(item.key)

    def _clear_current(self) -> None:
        self._visible = False
        self._current_key = None
        self._current_item = None

    def _on_action(self, notification_id: str, action_id: str) -> None:
        """卡片按钮被点击；告示上的按钮会顺带把来源静默。"""
        key = notification_id or (self._current_key or "")
        self.actionTriggered.emit(key, action_id)

        if not _is_prompt_key(key):
            return

        source = key[len(PROMPT_KEY_PREFIX) :]
        if not action_id.startswith("mute:"):
            return

        try:
            minutes = int(action_id.split(":", 1)[1])
        except ValueError:
            logger.warning("无法解析静默时长：%s", action_id)
            return

        if self._policy is not None:
            self._policy.mute_source(source, minutes)

    def _on_window_closed(self) -> None:
        """窗口被关闭（用户点关闭、自动消失或兜底关闭）。窗口实例保留，下次复用。"""
        if not self._visible:
            return

        key = self._current_key
        self._clear_current()
        if key is not None:
            self.dismissed.emit(key)

    def _apply_offset(self) -> None:
        """单窗口永远贴在屏幕顶部，不需要堆叠偏移。"""
        window = self._window
        if window is not None:
            window.set_stack_offset(0, animate=False)

    # ---- 屏幕变化 ----

    def _refresh_screens(self) -> None:
        """屏幕热插拔或主屏变化后，重新为窗口选择屏幕。"""
        window = self._window
        if window is None:
            return
        window.set_screen(choose_screen(self._screen_mode))
        self._apply_offset()

    def _attach_screen(self, screen: QScreen) -> None:
        screen.geometryChanged.connect(lambda _rect: self._apply_offset())
        screen.availableGeometryChanged.connect(lambda _rect: self._apply_offset())

    def _connect_screen_signals(self) -> None:
        app = QGuiApplication.instance()
        if app is None:
            return

        for screen in app.screens():
            self._attach_screen(screen)

        app.screenAdded.connect(self._on_screen_added)
        app.screenRemoved.connect(lambda _screen: self._refresh_screens())
        app.primaryScreenChanged.connect(lambda _screen: self._refresh_screens())

    def _on_screen_added(self, screen: QScreen) -> None:
        self._attach_screen(screen)
        self._refresh_screens()


def _is_prompt_key(key: str | None) -> bool:
    return bool(key) and str(key).startswith(PROMPT_KEY_PREFIX)
