"""通知窗口管理：最多同时显示 N 条，其余排队，关闭后补位。

窗口通过 ``window_factory`` 注入，单元测试可以传入不依赖 WebEngine 的假窗口，
从而在没有图形渲染的情况下验证队列、堆叠和补位逻辑。

接入 ``NotifyPolicy`` 后，快照里的每条通知会先过一遍策略：免打扰、临时静默和
同来源限流都会在这里拦掉；触发限流时改为弹一条“弹窗次数过多”的告示。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QGuiApplication, QScreen

from ..icons import icon_data_url
from ..notifications.dedupe import NotificationTracker, SnapshotDiff
from ..notifications.models import AppInfo, NotificationItem
from ..notify_policy import DECISION_SHOW, MUTE_CHOICES, NotifyPolicy, source_key
from .screen_utils import choose_screen

logger = logging.getLogger(__name__)

DEFAULT_MAX_VISIBLE = 3
DEFAULT_GAP = 10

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

    def height(self) -> int: ...


@dataclass
class _Entry:
    key: str
    item: NotificationItem
    window: Any
    screen: QScreen | None = None


class ToastManager(QObject):
    """把通知快照转换成屏幕顶部堆叠的横幅。

    关闭横幅只隐藏我们自己的窗口，不调用 WinRT 删除接口；
    “隐藏横幅”和“删除系统通知”保持为两个独立动作。
    """

    shown = Signal(str)
    dismissed = Signal(str)
    queued = Signal(str)
    baselineEstablished = Signal(int)
    #: 卡片上的按钮被点击，参数为 (横幅 key, 动作 id)。
    actionTriggered = Signal(str, str)

    def __init__(
        self,
        window_factory: Callable[[], ManagedWindow],
        *,
        max_visible: int = DEFAULT_MAX_VISIBLE,
        gap: int = DEFAULT_GAP,
        screen_mode: str = "cursor",
        policy: NotifyPolicy | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._window_factory = window_factory
        self._max_visible = max(1, int(max_visible))
        self._gap = max(0, int(gap))
        self._screen_mode = screen_mode
        self._policy = policy
        self._tracker = NotificationTracker()
        self._visible: list[_Entry] = []
        self._queue: list[NotificationItem] = []
        self._connect_screen_signals()

        if policy is not None:
            policy.burstDetected.connect(self.show_prompt)

    # ---- 只读状态 ----

    @property
    def max_visible(self) -> int:
        return self._max_visible

    @property
    def visible_count(self) -> int:
        return len(self._visible)

    @property
    def queued_count(self) -> int:
        return len(self._queue)

    @property
    def policy(self) -> NotifyPolicy | None:
        return self._policy

    def visible_keys(self) -> list[str]:
        return [entry.key for entry in self._visible]

    def queued_keys(self) -> list[str]:
        return [item.key for item in self._queue]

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
        """展示一条通知；已存在则原地更新，超出上限则进入队列。

        这个入口不做策略判断，告示卡片也走这里。
        """
        entry = self._find_visible(item.key)
        if entry is not None:
            entry.item = item
            entry.window.present(item.to_payload())
            return

        for index, queued in enumerate(self._queue):
            if queued.key == item.key:
                self._queue[index] = item
                return

        if len(self._visible) >= self._max_visible:
            self._queue.append(item)
            self.queued.emit(item.key)
            return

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
        entry = self._find_visible(key)
        if entry is not None:
            entry.window.request_dismiss()
            return

        self._queue = [item for item in self._queue if item.key != key]

    def dismiss_all(self) -> None:
        self._queue.clear()
        for entry in list(self._visible):
            entry.window.request_dismiss()

    # ---- 内部 ----

    def _consider(self, item: NotificationItem, *, count: bool) -> None:
        """按策略决定这条通知要不要弹。"""
        policy = self._policy
        if policy is None:
            self.notify(item)
            return

        decision = policy.decide(item, count=count)
        if decision == DECISION_SHOW:
            self.notify(item)
            return

        # 被拦下的通知直接丢弃，同时清掉队列里同一来源的旧通知。
        self._drop_queued(source_key(item))

    def _drop_queued(self, key: str) -> None:
        self._queue = [item for item in self._queue if source_key(item) != key]

    def _find_visible(self, key: str) -> _Entry | None:
        return next((entry for entry in self._visible if entry.key == key), None)

    def _show(self, item: NotificationItem) -> None:
        window = self._window_factory()
        screen = window.current_screen()
        window.set_screen(screen)

        entry = _Entry(key=item.key, item=item, window=window, screen=screen)
        window.closed.connect(lambda key=item.key: self._on_window_closed(key))
        window.contentResized.connect(lambda _width, _height: self._relayout())

        action_signal = getattr(window, "actionTriggered", None)
        if action_signal is not None:
            action_signal.connect(
                lambda notification_id, action_id, key=item.key: self._on_action(
                    key, notification_id, action_id
                )
            )

        self._visible.append(entry)
        window.present(item.to_payload())
        self.shown.emit(item.key)
        self._relayout(animate=False)

    def _on_action(self, key: str, notification_id: str, action_id: str) -> None:
        """卡片按钮被点击；告示上的按钮会顺带把来源静默。"""
        self.actionTriggered.emit(key, action_id)

        if not key.startswith(PROMPT_KEY_PREFIX):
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
        self._drop_queued(source)

    def _on_window_closed(self, key: str) -> None:
        entry = self._find_visible(key)
        if entry is None:
            return

        self._visible.remove(entry)
        window = entry.window
        try:
            window.closed.disconnect()
        except Exception:  # noqa: BLE001 - 窗口可能已经销毁
            pass
        delete_later = getattr(window, "deleteLater", None)
        if callable(delete_later):
            delete_later()

        self.dismissed.emit(key)
        self._relayout(animate=True)
        self._fill_from_queue()

    def _fill_from_queue(self) -> None:
        while self._queue and len(self._visible) < self._max_visible:
            self._show(self._queue.pop(0))

    def _relayout(self, animate: bool = True) -> None:
        """按屏幕分组，从上到下累加堆叠偏移。"""
        offsets: dict[int, int] = {}
        for entry in self._visible:
            group = id(entry.screen) if entry.screen is not None else 0
            offset = offsets.get(group, 0)
            entry.window.set_stack_offset(offset, animate=animate)
            offsets[group] = offset + max(0, int(entry.window.height())) + self._gap

    # ---- 屏幕变化 ----

    def _refresh_screens(self) -> None:
        """屏幕热插拔或主屏变化后，重新为可见窗口选择屏幕并重排。"""
        for entry in self._visible:
            screen = choose_screen(self._screen_mode)
            entry.screen = screen
            entry.window.set_screen(screen)
        self._relayout(animate=False)

    def _attach_screen(self, screen: QScreen) -> None:
        screen.geometryChanged.connect(lambda _rect: self._relayout(animate=False))
        screen.availableGeometryChanged.connect(
            lambda _rect: self._relayout(animate=False)
        )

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
