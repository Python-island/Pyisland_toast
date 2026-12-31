"""通知窗口管理：通知窗口只有一个，新通知立刻顶掉旧通知。

窗口通过 ``window_factory`` 注入，单元测试可以传入不依赖 WebEngine 的假窗口。
窗口实例只创建一次并反复复用：新通知到达时直接替换同一窗口里的内容，
旧通知不会另开窗口往下排，也没有等待队列。

接入 ``NotifyPolicy`` 后，快照里的每条通知会先过一遍策略：免打扰、临时静默和
同来源限流都会在这里拦掉；触发限流时改为在右上角另开一个窗口弹“弹窗次数过多”的告示。
告示不占用顶部中间的通知窗口，所以它等待用户选择期间，普通通知照常显示、不会被丢弃。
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
from ..notifications.models import REMOVE_ACTION_ID, AppInfo, NotificationItem
from ..notify_policy import DECISION_SHOW, MUTE_CHOICES, NotifyPolicy
from .screen_utils import choose_screen
from .webengine_profile import destroy_object

logger = logging.getLogger(__name__)

#: 限流告示的去重键前缀，后面跟来源标识。
PROMPT_KEY_PREFIX = "prompt:"
PROMPT_APP_ID = "pyisland.toast"
PROMPT_APP_NAME = "Pyisland Toast"
PROMPT_TITLE = "检测到{name}弹窗次数过多"
PROMPT_BODY = "是否要设为短时间不弹出？"

#: 告示卡片的最大宽度。右上角窗口比通知卡片窄，尽量不和顶部中间的通知重叠。
PROMPT_MAX_WIDTH = 340

#: 隐私模式下卡片统一显示的标题：不暴露应用名、原标题和正文。
PRIVACY_TITLE = "收到一条新通知"
#: 隐私模式下告示不显示来源名。
PROMPT_TITLE_PRIVACY = "检测到弹窗次数过多"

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
    """把通知快照转换成屏幕顶部的单条横幅，告示单独放在右上角。

    关闭语义有两种，都由卡片上的按钮触发：
    ``×`` 只隐藏我们自己的横幅，不碰系统通知；
    ``🗑`` 先隐藏横幅，再通过 ``removeRequested`` 请求控制器把这条通知从
    通知中心删掉。删除由通知源完成，失败时只记日志，不重新弹窗。
    """

    shown = Signal(str)
    dismissed = Signal(str)
    baselineEstablished = Signal(int)
    #: 卡片上的按钮被点击，参数为 (横幅 key, 动作 id)。
    actionTriggered = Signal(str, str)
    #: 用户要求删除系统通知，参数为 (横幅 key, WinRT native_id)。
    removeRequested = Signal(str, int)

    def __init__(
        self,
        window_factory: Callable[[], ManagedWindow],
        *,
        screen_mode: str = "cursor",
        policy: NotifyPolicy | None = None,
        prompt_window_factory: Callable[[], ManagedWindow] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._window_factory = window_factory
        # 告示窗口默认复用通知窗口的工厂（测试里可以只传一个）；
        # 正式运行时由 app.py 传入右上角锚点的窗口工厂。
        self._prompt_window_factory = prompt_window_factory or window_factory
        self._screen_mode = screen_mode
        self._policy = policy
        self._tracker = NotificationTracker()

        self._window: ManagedWindow | None = None
        self._current_key: str | None = None
        self._current_item: NotificationItem | None = None
        self._visible = False

        self._prompt_window: ManagedWindow | None = None
        self._prompt_key: str | None = None
        self._prompt_item: NotificationItem | None = None
        self._prompt_visible = False

        self._privacy = False

        self._connect_screen_signals()

        if policy is not None:
            policy.burstDetected.connect(self.show_prompt)

    # ---- 只读状态 ----

    @property
    def visible_count(self) -> int:
        """顶部通知窗口当前显示几条（单窗口，0 或 1）。"""
        return 1 if self._visible else 0

    @property
    def current_key(self) -> str | None:
        """通知窗口里显示的通知 key；没有显示时为 ``None``。"""
        return self._current_key if self._visible else None

    @property
    def current_item(self) -> NotificationItem | None:
        return self._current_item if self._visible else None

    @property
    def has_window(self) -> bool:
        """通知窗口实例是否已经创建（创建后一直复用）。"""
        return self._window is not None

    @property
    def prompt_key(self) -> str | None:
        """右上角告示窗口里的告示 key；没有显示时为 ``None``。"""
        return self._prompt_key if self._prompt_visible else None

    @property
    def prompt_item(self) -> NotificationItem | None:
        return self._prompt_item if self._prompt_visible else None

    @property
    def prompt_visible(self) -> bool:
        return self._prompt_visible

    @property
    def has_prompt_window(self) -> bool:
        """告示窗口实例是否已经创建（创建后一直复用）。"""
        return self._prompt_window is not None

    @property
    def policy(self) -> NotifyPolicy | None:
        return self._policy

    @property
    def privacy_mode(self) -> bool:
        """隐私模式：卡片只显示“收到一条新通知”。"""
        return self._privacy

    def set_privacy_mode(self, enabled: bool) -> None:
        """开关隐私模式；只影响之后展示的通知，已经显示的卡片不会改写。"""
        self._privacy = bool(enabled)
        logger.info("隐私模式已%s", "开启" if self._privacy else "关闭")

    def set_screen_mode(self, mode: str) -> None:
        """切换屏幕选择策略（``cursor`` / ``primary``），并立即重新定位两个窗口。"""
        self._screen_mode = mode
        self._refresh_screens()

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
        """在通知窗口里展示一条通知。

        同 key 原地更新；新 key 直接顶掉旧通知，旧通知立刻消失。
        告示 key 会自动转到右上角的告示窗口，不会占用通知窗口。

        这个入口不做策略判断。
        """
        if _is_prompt_key(item.key):
            self._present_prompt(item)
            return

        if self._visible and self._current_key == item.key:
            self._current_item = item
            window = self._window
            if window is not None:
                window.present(self._payload_for(item))
            return

        if self._visible and self._current_key is not None:
            replaced = self._current_key
            self._clear_current()
            self.dismissed.emit(replaced)

        self._show(item)

    def show_prompt(self, key: str, name: str, count: int = 0) -> None:
        """在右上角弹出“弹窗次数过多”的告示，带 5 分钟 / 半小时 / 一小时 三个按钮。

        告示有自己的窗口：通知窗口继续照常显示新通知，不会被告示挡住，也不用丢弃。
        同一个来源的告示只会有一条，重复触发时原地更新；不同来源触发时换成最新的告示。
        """
        item = NotificationItem(
            native_id=-1,
            creation_time=datetime.now().astimezone().isoformat(timespec="seconds"),
            app=AppInfo(
                app_id=PROMPT_APP_ID,
                name=PROMPT_APP_NAME,
                icon_data_url=icon_data_url(),
            ),
            title=(
                PROMPT_TITLE_PRIVACY
                if self._privacy
                else PROMPT_TITLE.format(name=name)
            ),
            body=PROMPT_BODY,
            sticky=True,
            key=f"{PROMPT_KEY_PREFIX}{key}",
            actions=MUTE_ACTIONS,
        )
        self._present_prompt(item)

    def dismiss(self, key: str) -> None:
        """仅隐藏我们自己的横幅，不删除系统通知。"""
        if _is_prompt_key(key):
            if not self._prompt_visible or self._prompt_key != key:
                return
            window = self._prompt_window
            if window is not None:
                window.request_dismiss()
            return

        if not self._visible or self._current_key != key:
            return
        window = self._window
        if window is not None:
            window.request_dismiss()

    def dismiss_all(self) -> None:
        """隐藏通知窗口和告示窗口里的内容。"""
        for window, visible in (
            (self._window, self._visible),
            (self._prompt_window, self._prompt_visible),
        ):
            if visible and window is not None:
                window.request_dismiss()

    def shutdown(self) -> None:
        """退出前调用：关闭并销毁两个窗口（连带 page），之后才能释放共享 profile。"""
        window = self._window
        prompt_window = self._prompt_window
        self._window = None
        self._prompt_window = None
        self._clear_current()
        self._clear_prompt()

        self._destroy_window(window, self._on_window_closed)
        self._destroy_window(prompt_window, self._on_prompt_closed)

    # ---- 内部 ----

    def _consider(self, item: NotificationItem, *, count: bool) -> None:
        """按策略决定这条通知要不要弹。"""
        policy = self._policy
        if policy is None:
            self.notify(item)
            return

        if policy.decide(item, count=count) == DECISION_SHOW:
            self.notify(item)
        # 被策略拦下的通知直接丢弃：单窗口没有队列，也不补弹。

    def _ensure_window(self) -> ManagedWindow:
        window = self._window
        if window is not None:
            return window

        window = self._window_factory()
        self._window = window
        self._connect_window(window, self._on_window_closed)
        return window

    def _ensure_prompt_window(self) -> ManagedWindow:
        window = self._prompt_window
        if window is not None:
            return window

        window = self._prompt_window_factory()
        self._prompt_window = window
        self._connect_window(window, self._on_prompt_closed)
        return window

    def _connect_window(self, window: ManagedWindow, on_closed: Callable[[], None]) -> None:
        window.closed.connect(on_closed)
        window.contentResized.connect(lambda _width, _height: self._apply_offset())

        action_signal = getattr(window, "actionTriggered", None)
        if action_signal is not None:
            action_signal.connect(self._on_action)

        window.set_screen(window.current_screen())
        self._apply_offset()

    def _show(self, item: NotificationItem) -> None:
        window = self._ensure_window()
        self._current_key = item.key
        self._current_item = item
        self._visible = True

        window.present(self._payload_for(item))
        self.shown.emit(item.key)

    def _payload_for(self, item: NotificationItem) -> dict:
        """生成发给前端的 payload；隐私模式下只保留一条通用提示。"""
        payload = item.to_payload()
        if not self._privacy:
            return payload

        return {
            "id": item.key,
            "appName": "",
            "title": PRIVACY_TITLE,
            "body": "",
            "icon": "",
            "timestamp": payload.get("timestamp", ""),
            "duration": payload.get("duration"),
            "sticky": item.sticky,
            "actions": [],
            "canRemove": item.native_id >= 0,
        }

    def _present_prompt(self, item: NotificationItem) -> None:
        key = item.key
        payload = item.to_payload()
        # 前端据此把卡片收窄并允许标题、正文换行。
        payload["prompt"] = True
        payload["maxWidth"] = PROMPT_MAX_WIDTH

        if self._prompt_visible and self._prompt_key == key:
            self._prompt_item = item
            window = self._prompt_window
            if window is not None:
                window.present(payload)
            return

        if self._prompt_visible and self._prompt_key is not None:
            replaced = self._prompt_key
            self._clear_prompt()
            self.dismissed.emit(replaced)

        window = self._ensure_prompt_window()
        self._prompt_key = key
        self._prompt_item = item
        self._prompt_visible = True

        window.present(payload)
        self.shown.emit(key)

    def _clear_current(self) -> None:
        self._visible = False
        self._current_key = None
        self._current_item = None

    def _clear_prompt(self) -> None:
        self._prompt_visible = False
        self._prompt_key = None
        self._prompt_item = None

    def _destroy_window(
        self,
        window: ManagedWindow | None,
        on_closed: Callable[[], None],
    ) -> None:
        if window is None:
            return

        try:
            window.closed.disconnect(on_closed)
        except Exception:  # noqa: BLE001 - 窗口可能已经销毁
            pass

        close = getattr(window, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001 - 退出阶段不再抛错
                logger.debug("关闭窗口失败", exc_info=True)

        destroy_object(window)

    def _on_action(self, notification_id: str, action_id: str) -> None:
        """卡片按钮被点击；告示上的按钮会顺带把来源静默。"""
        key = notification_id or (self._current_key or self._prompt_key or "")
        self.actionTriggered.emit(key, action_id)

        if action_id == REMOVE_ACTION_ID:
            self._request_remove(key)
            return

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

    def _request_remove(self, key: str) -> None:
        """把“删除系统通知”的请求交给控制器；只对真实通知有效。"""
        if _is_prompt_key(key):
            return

        item = self._current_item if self._visible and self._current_key == key else None
        if item is None:
            logger.info("删除请求对应的通知已经不在窗口里，忽略：%s", key)
            return
        if item.native_id < 0:
            return

        self.removeRequested.emit(key, item.native_id)

    def _on_window_closed(self) -> None:
        """通知窗口被关闭（用户点关闭、自动消失或兜底关闭）。窗口实例保留，下次复用。"""
        if not self._visible:
            return

        key = self._current_key
        self._clear_current()
        if key is not None:
            self.dismissed.emit(key)

    def _on_prompt_closed(self) -> None:
        """告示窗口被关闭（用户点按钮、点关闭或兜底关闭）。窗口实例保留，下次复用。"""
        if not self._prompt_visible:
            return

        key = self._prompt_key
        self._clear_prompt()
        if key is not None:
            self.dismissed.emit(key)

    def _apply_offset(self) -> None:
        """两个窗口都固定在自己的锚点上，不需要堆叠偏移。"""
        for window in (self._window, self._prompt_window):
            if window is not None:
                window.set_stack_offset(0, animate=False)

    # ---- 屏幕变化 ----

    def _refresh_screens(self) -> None:
        """屏幕热插拔、主屏变化或配置改了屏幕策略后，重新为两个窗口选择屏幕。"""
        screen = None
        for window in (self._window, self._prompt_window):
            if window is None:
                continue
            if screen is None:
                screen = choose_screen(self._screen_mode)

            set_mode = getattr(window, "set_screen_mode", None)
            if callable(set_mode):
                set_mode(self._screen_mode)
            window.set_screen(screen)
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
