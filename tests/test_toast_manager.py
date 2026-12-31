"""ToastManager 单元测试：使用不依赖 WebEngine 的假窗口。

验证基线、单窗口替换（新通知立刻顶掉旧通知）、原地更新、关闭语义
（``×`` 仅隐藏横幅、``🗑`` 额外请求删除系统通知），
告示使用独立的右上角窗口（不挡通知、不丢弃通知），
以及接入通知策略后的免打扰、限流告示和静默按钮。
"""

from __future__ import annotations

import unittest

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from pyisland_toast.notifications.models import AppInfo, NotificationItem
from pyisland_toast.notify_policy import NotifyPolicy, source_key
from pyisland_toast.windows.toast_manager import (
    PRIVACY_TITLE,
    PROMPT_BODY,
    PROMPT_KEY_PREFIX,
    PROMPT_MAX_WIDTH,
    PROMPT_TITLE,
    PROMPT_TITLE_PRIVACY,
    ToastManager,
)

APP = AppInfo(app_id="app", name="测试应用")
_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication([])


def make_item(native_id: int, **overrides) -> NotificationItem:
    data = {
        "native_id": native_id,
        "creation_time": "2026-12-28T06:30:00+00:00",
        "app": APP,
        "title": f"标题 {native_id}",
        "body": f"正文 {native_id}",
    }
    data.update(overrides)
    return NotificationItem(**data)


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeWindow(QObject):
    """实现 ManagedWindow 协议的假窗口，记录管理器的每一次调用。"""

    closed = Signal()
    contentResized = Signal(int, int)
    actionTriggered = Signal(str, str)

    def __init__(self, height: int = 60, close_log: list[str] | None = None) -> None:
        super().__init__()
        self.payloads: list[dict] = []
        self.offsets: list[tuple[int, bool]] = []
        self.screen_modes: list[str] = []
        self.dismiss_requests = 0
        self._close_log = close_log if close_log is not None else []
        self._height = height
        self._screen = None

    # ---- ManagedWindow 接口 ----

    def present(self, payload: dict, duration_ms: int | None = None) -> None:
        data = dict(payload)
        if duration_ms is not None:
            data["duration"] = duration_ms
        self.payloads.append(data)
        # 模拟前端上报尺寸。
        self.contentResized.emit(self._height, self._height)

    def request_dismiss(self) -> None:
        self.dismiss_requests += 1
        self.closed.emit()

    def set_stack_offset(self, offset: int, animate: bool = True) -> None:
        self.offsets.append((offset, animate))

    def set_screen(self, screen) -> None:
        self._screen = screen

    def set_screen_mode(self, mode: str) -> None:
        self.screen_modes.append(mode)

    def current_screen(self):
        return self._screen

    def close(self) -> bool:  # noqa: A003 - 模拟 QWidget 接口
        self._close_log.append("close")
        return True

    # ---- 测试辅助 ----

    @property
    def offset(self) -> int:
        return self.offsets[-1][0] if self.offsets else 0

    @property
    def payload(self) -> dict:
        return self.payloads[-1]

    def resize_content(self, height: int) -> None:
        self._height = height
        self.contentResized.emit(height, height)

    def click_action(self, action_id: str, notification_id: str = "") -> None:
        """模拟前端点击卡片上的按钮。"""
        self.actionTriggered.emit(notification_id, action_id)


class ToastManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.windows: list[FakeWindow] = []
        self.prompt_windows: list[FakeWindow] = []
        self.close_log: list[str] = []
        self.shown: list[str] = []
        self.dismissed: list[str] = []
        self.remove_requests: list[tuple[str, int]] = []
        self.manager = ToastManager(
            self._factory,
            screen_mode="primary",
            prompt_window_factory=self._prompt_factory,
        )
        self.manager.shown.connect(self.shown.append)
        self.manager.dismissed.connect(self.dismissed.append)
        self.manager.removeRequested.connect(
            lambda key, native_id: self.remove_requests.append((key, native_id))
        )

    def _factory(self) -> FakeWindow:
        window = FakeWindow(close_log=self.close_log)
        self.windows.append(window)
        return window

    def _prompt_factory(self) -> FakeWindow:
        window = FakeWindow(close_log=self.close_log)
        self.prompt_windows.append(window)
        return window

    # ---- 基线 ----

    def test_first_snapshot_only_builds_baseline(self) -> None:
        diff = self.manager.handle_snapshot([make_item(1), make_item(2)])

        self.assertTrue(diff.baseline)
        self.assertEqual(self.windows, [])
        self.assertEqual(self.manager.visible_count, 0)

    def test_repeated_snapshot_does_not_create_windows(self) -> None:
        self.manager.handle_snapshot([make_item(1)])
        diff = self.manager.handle_snapshot([make_item(1)])

        self.assertFalse(diff.has_changes)
        self.assertEqual(self.windows, [])

    def test_reset_baseline_makes_next_snapshot_silent(self) -> None:
        self.manager.handle_snapshot([])
        self.manager.notify(make_item(1))

        self.manager.reset_baseline()
        diff = self.manager.handle_snapshot([make_item(1), make_item(2)])

        self.assertTrue(diff.baseline)
        self.assertEqual(self.manager.visible_count, 1)
        self.assertEqual(self.manager.visible_keys(), [make_item(1).key])

    # ---- 单窗口替换 ----

    def test_new_notification_creates_window_with_payload(self) -> None:
        self.manager.handle_snapshot([])
        item = make_item(1)
        self.manager.handle_snapshot([item])

        self.assertEqual(len(self.windows), 1)
        payload = self.windows[0].payloads[-1]
        self.assertEqual(payload["id"], item.key)
        self.assertEqual(payload["title"], item.title)
        self.assertEqual(payload["body"], item.body)
        self.assertEqual(self.manager.visible_keys(), [item.key])

    def test_sticky_flag_is_forwarded(self) -> None:
        self.manager.notify(make_item(1, sticky=True))
        self.assertTrue(self.windows[0].payloads[-1]["sticky"])

    def test_new_notification_replaces_old_in_same_window(self) -> None:
        first = make_item(1)
        second = make_item(2)

        self.manager.notify(first)
        self.manager.notify(second)

        # 只有一个窗口，内容被直接替换，旧通知不再往下排。
        self.assertEqual(len(self.windows), 1)
        window = self.windows[0]
        self.assertEqual(len(window.payloads), 2)
        self.assertEqual(window.payload["id"], second.key)
        self.assertEqual(self.manager.visible_count, 1)
        self.assertEqual(self.manager.visible_keys(), [second.key])
        self.assertEqual(self.dismissed, [first.key])
        self.assertEqual(self.shown, [first.key, second.key])
        # 旧通知立刻消失：没有播放离场动画，也没有销毁窗口。
        self.assertEqual(window.dismiss_requests, 0)

    def test_many_notifications_never_create_second_window(self) -> None:
        for native_id in range(1, 8):
            self.manager.notify(make_item(native_id))

        self.assertEqual(len(self.windows), 1)
        self.assertEqual(self.windows[0].payload["id"], make_item(7).key)
        self.assertEqual(self.manager.visible_keys(), [make_item(7).key])

    def test_single_window_stays_at_top(self) -> None:
        for native_id in (1, 2, 3):
            self.manager.notify(make_item(native_id))

        self.windows[0].resize_content(120)
        self.assertEqual(self.windows[0].offset, 0)

    # ---- 更新与关闭语义 ----

    def test_same_key_updates_window_in_place(self) -> None:
        self.manager.notify(make_item(1))
        self.manager.notify(make_item(1, body="新正文"))

        self.assertEqual(len(self.windows), 1)
        self.assertEqual(len(self.windows[0].payloads), 2)
        self.assertEqual(self.windows[0].payloads[-1]["body"], "新正文")
        self.assertEqual(self.dismissed, [])

    def test_snapshot_update_and_removal(self) -> None:
        self.manager.handle_snapshot([make_item(1)])
        self.manager.handle_snapshot([make_item(1, body="更新")])

        self.assertEqual(len(self.windows), 1)
        self.assertEqual(self.windows[0].payloads[-1]["body"], "更新")

        # 系统通知消失时只隐藏横幅：只调用 request_dismiss，不删除系统通知。
        self.manager.handle_snapshot([])
        self.assertEqual(self.windows[0].dismiss_requests, 1)
        self.assertEqual(self.manager.visible_count, 0)
        self.assertEqual(self.dismissed, [make_item(1).key])

    def test_window_is_reused_after_close(self) -> None:
        self.manager.notify(make_item(1))
        window = self.windows[0]
        window.request_dismiss()
        self.assertEqual(self.manager.visible_count, 0)

        self.manager.notify(make_item(2))

        # 窗口实例没有被销毁，下一条通知继续复用它。
        self.assertEqual(len(self.windows), 1)
        self.assertTrue(self.manager.has_window)
        self.assertEqual(window.payload["id"], make_item(2).key)
        self.assertEqual(self.manager.visible_keys(), [make_item(2).key])

    def test_dismiss_only_affects_current_notification(self) -> None:
        self.manager.notify(make_item(1))
        self.manager.dismiss(make_item(2).key)
        self.assertEqual(self.windows[0].dismiss_requests, 0)

        self.manager.dismiss(make_item(1).key)
        self.assertEqual(self.windows[0].dismiss_requests, 1)
        self.assertEqual(self.manager.visible_count, 0)

    def test_dismiss_unknown_key_is_harmless(self) -> None:
        self.manager.dismiss("not-exist")
        self.assertEqual(self.windows, [])

    def test_dismiss_all_hides_current_notification(self) -> None:
        self.manager.notify(make_item(1))
        self.manager.dismiss_all()

        self.assertEqual(self.windows[0].dismiss_requests, 1)
        self.assertEqual(self.manager.visible_count, 0)

    def test_double_close_is_ignored(self) -> None:
        self.manager.notify(make_item(1))
        window = self.windows[0]

        window.request_dismiss()
        window.request_dismiss()

        self.assertEqual(self.manager.visible_count, 0)
        self.assertEqual(self.dismissed, [make_item(1).key])

    # ---- 删除系统通知 ----

    def test_remove_action_requests_system_removal(self) -> None:
        item = make_item(1)
        self.manager.notify(item)

        self.windows[0].click_action("remove", item.key)

        self.assertEqual(self.remove_requests, [(item.key, 1)])

    def test_hide_action_never_requests_system_removal(self) -> None:
        item = make_item(1)
        self.manager.notify(item)

        self.windows[0].click_action("close", item.key)
        self.windows[0].request_dismiss()

        self.assertEqual(self.remove_requests, [])
        self.assertEqual(self.manager.visible_count, 0)

    def test_remove_action_for_stale_key_is_ignored(self) -> None:
        self.manager.notify(make_item(1))

        self.windows[0].click_action("remove", make_item(2).key)

        self.assertEqual(self.remove_requests, [])

    def test_remove_action_on_prompt_is_ignored(self) -> None:
        self.manager.show_prompt("app", "测试应用", 5)

        self.prompt_windows[0].click_action("remove", f"{PROMPT_KEY_PREFIX}app")

        self.assertEqual(self.remove_requests, [])

    def test_payload_can_remove_flag(self) -> None:
        self.manager.notify(make_item(1))
        self.assertTrue(self.windows[0].payload["canRemove"])

        self.manager.show_prompt("app", "测试应用", 5)
        self.assertFalse(self.prompt_windows[0].payload["canRemove"])

    def test_privacy_payload_keeps_can_remove(self) -> None:
        self.manager.set_privacy_mode(True)
        self.manager.notify(make_item(1))

        payload = self.windows[0].payload
        self.assertEqual(payload["title"], PRIVACY_TITLE)
        self.assertTrue(payload["canRemove"])

    # ---- 告示窗口（右上角，独立于通知窗口） ----

    def test_prompt_uses_separate_window(self) -> None:
        self.manager.show_prompt("app", "测试应用", 5)
        prompt_key = f"{PROMPT_KEY_PREFIX}app"

        # 告示不占通知窗口：通知窗口此时还没创建。
        self.assertEqual(self.windows, [])
        self.assertEqual(len(self.prompt_windows), 1)
        self.assertEqual(self.manager.visible_count, 0)
        self.assertEqual(self.manager.prompt_key, prompt_key)
        self.assertTrue(self.manager.prompt_visible)

        payload = self.prompt_windows[0].payload
        self.assertEqual(payload["id"], prompt_key)
        self.assertEqual(payload["title"], PROMPT_TITLE.format(name="测试应用"))
        self.assertEqual(payload["body"], PROMPT_BODY)
        self.assertTrue(payload["sticky"])
        self.assertTrue(payload["prompt"])
        self.assertEqual(payload["maxWidth"], PROMPT_MAX_WIDTH)
        self.assertEqual(
            [action["id"] for action in payload["actions"]],
            ["mute:5", "mute:30", "mute:60"],
        )
        self.assertEqual(
            [action["label"] for action in payload["actions"]],
            ["5分钟", "半小时", "一小时"],
        )

    def test_notifications_are_not_dropped_while_prompt_pending(self) -> None:
        self.manager.show_prompt("app", "测试应用", 5)
        prompt_payloads = len(self.prompt_windows[0].payloads)

        self.manager.notify(make_item(1))
        self.manager.notify(make_item(2))

        # 通知照常显示在顶部窗口，告示原样留在右上角，谁也不顶掉谁。
        self.assertEqual(len(self.windows), 1)
        self.assertEqual(self.windows[0].payload["id"], make_item(2).key)
        self.assertEqual(self.manager.visible_keys(), [make_item(2).key])
        self.assertEqual(self.manager.prompt_key, f"{PROMPT_KEY_PREFIX}app")
        self.assertEqual(len(self.prompt_windows[0].payloads), prompt_payloads)

    def test_same_prompt_updates_in_place(self) -> None:
        self.manager.show_prompt("app", "测试应用", 5)
        self.manager.show_prompt("app", "测试应用", 6)

        self.assertEqual(len(self.prompt_windows), 1)
        self.assertEqual(len(self.prompt_windows[0].payloads), 2)
        self.assertEqual(self.dismissed, [])

    def test_new_prompt_replaces_old_prompt(self) -> None:
        self.manager.show_prompt("app", "测试应用", 5)
        self.manager.show_prompt("other", "邮件", 6)

        self.assertEqual(len(self.prompt_windows), 1)
        self.assertEqual(self.manager.prompt_key, f"{PROMPT_KEY_PREFIX}other")
        self.assertEqual(self.dismissed, [f"{PROMPT_KEY_PREFIX}app"])

    def test_prompt_and_notification_close_independently(self) -> None:
        self.manager.show_prompt("app", "测试应用", 5)
        self.manager.notify(make_item(1))

        self.prompt_windows[0].request_dismiss()
        self.assertIsNone(self.manager.prompt_key)
        self.assertEqual(self.manager.visible_keys(), [make_item(1).key])

        self.windows[0].request_dismiss()
        self.assertEqual(self.manager.visible_count, 0)

    def test_dismiss_all_hides_prompt_and_notification(self) -> None:
        self.manager.show_prompt("app", "测试应用", 5)
        self.manager.notify(make_item(1))

        self.manager.dismiss_all()

        self.assertEqual(self.windows[0].dismiss_requests, 1)
        self.assertEqual(self.prompt_windows[0].dismiss_requests, 1)
        self.assertEqual(self.manager.visible_count, 0)
        self.assertIsNone(self.manager.prompt_key)

    # ---- 隐私模式 ----

    def test_privacy_mode_hides_content(self) -> None:
        self.manager.set_privacy_mode(True)
        self.manager.notify(make_item(1))

        payload = self.windows[0].payload
        self.assertEqual(payload["id"], make_item(1).key)
        self.assertEqual(payload["title"], PRIVACY_TITLE)
        self.assertEqual(payload["body"], "")
        self.assertEqual(payload["appName"], "")
        self.assertEqual(payload["icon"], "")
        self.assertEqual(payload["actions"], [])

    def test_privacy_mode_applies_to_updates(self) -> None:
        self.manager.set_privacy_mode(True)
        self.manager.notify(make_item(1))
        self.manager.notify(make_item(1, body="新正文"))

        self.assertEqual(len(self.windows[0].payloads), 2)
        self.assertEqual(self.windows[0].payload["body"], "")
        self.assertEqual(self.windows[0].payload["title"], PRIVACY_TITLE)

    def test_privacy_mode_off_keeps_content(self) -> None:
        self.manager.notify(make_item(1))

        self.assertFalse(self.manager.privacy_mode)
        self.assertEqual(self.windows[0].payload["title"], "标题 1")
        self.assertEqual(self.windows[0].payload["body"], "正文 1")

    def test_privacy_mode_hides_prompt_source(self) -> None:
        self.manager.set_privacy_mode(True)
        self.manager.show_prompt("app", "测试应用", 5)

        self.assertEqual(
            self.prompt_windows[0].payload["title"], PROMPT_TITLE_PRIVACY
        )

    def test_screen_mode_change_reaches_both_windows(self) -> None:
        self.manager.notify(make_item(1))
        self.manager.show_prompt("app", "测试应用", 5)

        self.manager.set_screen_mode("primary")

        self.assertEqual(self.windows[0].screen_modes[-1], "primary")
        self.assertEqual(self.prompt_windows[0].screen_modes[-1], "primary")

    # ---- 退出清理 ----

    def test_shutdown_destroys_both_windows_and_is_idempotent(self) -> None:
        self.manager.notify(make_item(1))
        self.manager.show_prompt("app", "测试应用", 5)
        window = self.windows[0]
        prompt_window = self.prompt_windows[0]

        self.manager.shutdown()

        self.assertFalse(self.manager.has_window)
        self.assertFalse(self.manager.has_prompt_window)
        self.assertEqual(self.manager.visible_count, 0)
        self.assertIsNone(self.manager.prompt_key)
        self.assertEqual(self.close_log, ["close", "close"])

        for target in (window, prompt_window):
            deleted = False
            try:
                target.objectName()
            except RuntimeError:
                deleted = True
            self.assertTrue(deleted, "窗口应该已被立即销毁")

        # 重复调用不应报错。
        self.manager.shutdown()


class PolicyIntegrationTests(unittest.TestCase):
    """接入 NotifyPolicy 后的行为：免打扰、限流告示和静默按钮。"""

    def setUp(self) -> None:
        self.windows: list[FakeWindow] = []
        self.prompt_windows: list[FakeWindow] = []
        self.clock = FakeClock()
        self.policy = NotifyPolicy(
            burst_threshold=3,
            burst_window_s=10.0,
            burst_cooldown_s=60.0,
            clock=self.clock,
            mute_clock=self.clock,
        )
        self.manager = ToastManager(
            self._factory,
            screen_mode="primary",
            policy=self.policy,
            prompt_window_factory=self._prompt_factory,
        )
        self.actions: list[tuple[str, str]] = []
        self.manager.actionTriggered.connect(
            lambda key, action_id: self.actions.append((key, action_id))
        )
        # 先建立空基线，之后的快照才会产生差异。
        self.manager.handle_snapshot([])

    def _factory(self) -> FakeWindow:
        window = FakeWindow()
        self.windows.append(window)
        return window

    def _prompt_factory(self) -> FakeWindow:
        window = FakeWindow()
        self.prompt_windows.append(window)
        return window

    @property
    def window(self) -> FakeWindow | None:
        return self.windows[0] if self.windows else None

    @property
    def prompt_window(self) -> FakeWindow | None:
        return self.prompt_windows[0] if self.prompt_windows else None

    @property
    def source(self) -> str:
        return source_key(make_item(1))

    @property
    def prompt_key(self) -> str:
        return f"{PROMPT_KEY_PREFIX}{self.source}"

    def _is_prompt(self) -> bool:
        prompt_window = self.prompt_window
        return prompt_window is not None and str(
            prompt_window.payload["id"]
        ).startswith(PROMPT_KEY_PREFIX)

    # ---- 免打扰 ----

    def test_do_not_disturb_drops_new_notifications(self) -> None:
        self.policy.set_do_not_disturb(True)
        self.manager.handle_snapshot([make_item(1)])

        self.assertEqual(self.windows, [])
        self.assertEqual(self.prompt_windows, [])
        self.assertEqual(self.manager.visible_count, 0)

    def test_turning_off_do_not_disturb_shows_again(self) -> None:
        self.policy.set_do_not_disturb(True)
        self.manager.handle_snapshot([make_item(1)])
        self.policy.set_do_not_disturb(False)

        # 免打扰期间到达的通知不会补弹，只展示之后新出现的。
        self.manager.handle_snapshot([make_item(1), make_item(2)])
        self.assertEqual(self.manager.visible_count, 1)
        self.assertEqual(self.manager.visible_keys(), [make_item(2).key])

    # ---- 限流告示 ----

    def test_burst_shows_prompt_in_separate_window(self) -> None:
        self.manager.handle_snapshot([make_item(1), make_item(2), make_item(3)])

        # 第三条触发限流：告示弹在右上角，通知窗口保留上一条。
        self.assertEqual(len(self.windows), 1)
        self.assertEqual(len(self.prompt_windows), 1)
        self.assertTrue(self._is_prompt())
        self.assertEqual(self.manager.prompt_key, self.prompt_key)
        self.assertEqual(self.manager.visible_keys(), [make_item(2).key])

        payload = self.prompt_window.payload
        self.assertEqual(payload["id"], self.prompt_key)
        self.assertEqual(payload["title"], PROMPT_TITLE.format(name="测试应用"))
        self.assertEqual(payload["body"], PROMPT_BODY)
        self.assertTrue(payload["sticky"])
        self.assertEqual(
            [action["id"] for action in payload["actions"]],
            ["mute:5", "mute:30", "mute:60"],
        )
        self.assertEqual(
            [action["label"] for action in payload["actions"]],
            ["5分钟", "半小时", "一小时"],
        )

    def test_prompt_stays_until_user_acts(self) -> None:
        self.manager.handle_snapshot([make_item(1), make_item(2), make_item(3)])
        prompt_payloads = len(self.prompt_window.payloads)

        self.manager.handle_snapshot(
            [make_item(native_id) for native_id in (1, 2, 3, 4, 5)]
        )

        # 触发限流的来源在冷却期内不再弹横幅，告示也不会重复弹出。
        self.assertTrue(self._is_prompt())
        self.assertEqual(len(self.prompt_window.payloads), prompt_payloads)
        self.assertEqual(self.manager.visible_keys(), [make_item(2).key])

    def test_other_source_still_shows_while_prompt_pending(self) -> None:
        self.manager.handle_snapshot([make_item(1), make_item(2), make_item(3)])
        other = AppInfo(app_id="other", name="邮件")

        self.manager.handle_snapshot(
            [make_item(1), make_item(2), make_item(3), make_item(4, app=other)]
        )

        # 告示在等选择时，其他来源的通知照常显示，不会被丢弃。
        self.assertTrue(self._is_prompt())
        self.assertEqual(self.manager.visible_keys(), [make_item(4, app=other).key])

    def test_updates_do_not_trigger_prompt(self) -> None:
        self.manager.handle_snapshot([make_item(1)])
        for index in range(5):
            self.manager.handle_snapshot([make_item(1, body=f"更新 {index}")])

        self.assertFalse(self._is_prompt())
        self.assertEqual(self.window.payload["body"], "更新 4")

    def test_other_source_is_not_interrupted(self) -> None:
        other = AppInfo(app_id="other", name="邮件")
        self.manager.handle_snapshot(
            [make_item(1), make_item(2), make_item(3, app=other)]
        )

        self.assertFalse(self._is_prompt())
        self.assertEqual(self.manager.visible_keys(), [make_item(3, app=other).key])

    # ---- 告示按钮 ----

    def test_prompt_button_mutes_source(self) -> None:
        self.manager.handle_snapshot([make_item(1), make_item(2), make_item(3)])
        self.prompt_window.click_action("mute:30", self.prompt_key)

        self.assertEqual(self.actions, [(self.prompt_key, "mute:30")])
        self.assertTrue(self.policy.is_muted(self.source))
        self.assertEqual(self.policy.muted_remaining(self.source), 1800)

        # 前端点完按钮会关闭告示；之后该来源不再弹横幅。
        self.prompt_window.request_dismiss()
        self.assertIsNone(self.manager.prompt_key)

        payloads = len(self.window.payloads)
        self.manager.handle_snapshot(
            [make_item(native_id) for native_id in (1, 2, 3, 6)]
        )
        self.assertEqual(len(self.window.payloads), payloads)

    def test_unknown_action_does_not_mute(self) -> None:
        self.manager.handle_snapshot([make_item(1), make_item(2), make_item(3)])
        self.prompt_window.click_action("close", self.prompt_key)

        self.assertEqual(self.actions, [(self.prompt_key, "close")])
        self.assertFalse(self.policy.is_muted(self.source))

    def test_action_on_normal_card_only_emits(self) -> None:
        self.manager.handle_snapshot([make_item(1)])
        self.window.click_action("close", make_item(1).key)

        self.assertEqual(self.actions, [(make_item(1).key, "close")])
        self.assertFalse(self.policy.is_muted(self.source))

    def test_muted_source_returns_after_expiry(self) -> None:
        self.policy.mute_source(self.source, 5)
        self.manager.handle_snapshot([make_item(1)])
        self.assertEqual(self.windows, [])

        self.clock.advance(301)
        self.manager.handle_snapshot([make_item(1), make_item(2)])
        # 静默期间到达的通知同样不会补弹。
        self.assertEqual(self.manager.visible_count, 1)
        self.assertEqual(self.manager.visible_keys(), [make_item(2).key])


if __name__ == "__main__":
    unittest.main()
