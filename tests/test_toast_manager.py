"""ToastManager 单元测试：使用不依赖 WebEngine 的假窗口。

验证基线、排队、堆叠偏移、关闭补位、原地更新和仅隐藏横幅的关闭语义，
以及接入通知策略后的免打扰、限流告示和静默按钮。
"""

from __future__ import annotations

import unittest

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from pyisland_toast.notifications.models import AppInfo, NotificationItem
from pyisland_toast.notify_policy import NotifyPolicy, source_key
from pyisland_toast.windows.toast_manager import (
    PROMPT_BODY,
    PROMPT_KEY_PREFIX,
    PROMPT_TITLE,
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

    def __init__(self, height: int = 60) -> None:
        super().__init__()
        self.payloads: list[dict] = []
        self.offsets: list[tuple[int, bool]] = []
        self.dismiss_requests = 0
        self.deleted = False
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

    def current_screen(self):
        return self._screen

    def height(self) -> int:
        return self._height

    def deleteLater(self) -> None:  # noqa: N802 - 模拟 QWidget 接口
        self.deleted = True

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
        self.manager = ToastManager(
            self._factory,
            max_visible=3,
            gap=10,
            screen_mode="primary",
        )

    def _factory(self) -> FakeWindow:
        window = FakeWindow()
        self.windows.append(window)
        return window

    # ---- 基线 ----

    def test_first_snapshot_only_builds_baseline(self) -> None:
        diff = self.manager.handle_snapshot([make_item(1), make_item(2)])

        self.assertTrue(diff.baseline)
        self.assertEqual(self.windows, [])
        self.assertEqual(self.manager.visible_count, 0)
        self.assertEqual(self.manager.queued_count, 0)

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

    # ---- 展示 ----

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

    def test_windows_stack_from_top_with_gap(self) -> None:
        for native_id in (1, 2, 3):
            self.manager.notify(make_item(native_id))

        # 假窗口高度 60，间距 10。
        self.assertEqual([window.offset for window in self.windows], [0, 70, 140])

    def test_offsets_follow_content_resize(self) -> None:
        for native_id in (1, 2, 3):
            self.manager.notify(make_item(native_id))

        self.windows[0].resize_content(120)
        self.assertEqual([window.offset for window in self.windows], [0, 130, 200])

    # ---- 队列 ----

    def test_extra_notifications_wait_in_queue(self) -> None:
        for native_id in (1, 2, 3, 4):
            self.manager.notify(make_item(native_id))

        self.assertEqual(len(self.windows), 3)
        self.assertEqual(self.manager.visible_count, 3)
        self.assertEqual(self.manager.queued_count, 1)
        self.assertEqual(self.manager.queued_keys(), [make_item(4).key])

    def test_closing_window_refills_queue_and_reflows(self) -> None:
        for native_id in (1, 2, 3, 4):
            self.manager.notify(make_item(native_id))

        first = self.windows[0]
        first.request_dismiss()

        self.assertTrue(first.deleted)
        self.assertEqual(len(self.windows), 4)
        self.assertEqual(self.manager.visible_count, 3)
        self.assertEqual(self.manager.queued_count, 0)

        refilled = self.windows[3]
        self.assertEqual(refilled.payloads[-1]["id"], make_item(4).key)
        # 关闭后其余窗口上移，新窗口补到最后。
        self.assertEqual([window.offset for window in self.windows[1:]], [0, 70, 140])

    def test_queued_notification_can_be_updated(self) -> None:
        for native_id in (1, 2, 3, 4):
            self.manager.notify(make_item(native_id))

        self.manager.notify(make_item(4, body="排队中更新"))
        self.assertEqual(self.manager.queued_count, 1)
        self.assertEqual(len(self.windows), 3)

        self.windows[0].request_dismiss()
        self.assertEqual(self.windows[3].payloads[-1]["body"], "排队中更新")

    def test_dismiss_removes_queued_notification(self) -> None:
        for native_id in (1, 2, 3, 4):
            self.manager.notify(make_item(native_id))

        self.manager.dismiss(make_item(4).key)
        self.assertEqual(self.manager.queued_count, 0)
        self.assertEqual(len(self.windows), 3)

    def test_dismiss_unknown_key_is_harmless(self) -> None:
        self.manager.dismiss("not-exist")
        self.assertEqual(self.windows, [])

    # ---- 更新与关闭语义 ----

    def test_same_key_updates_window_in_place(self) -> None:
        self.manager.notify(make_item(1))
        self.manager.notify(make_item(1, body="新正文"))

        self.assertEqual(len(self.windows), 1)
        self.assertEqual(len(self.windows[0].payloads), 2)
        self.assertEqual(self.windows[0].payloads[-1]["body"], "新正文")

    def test_snapshot_update_and_removal(self) -> None:
        self.manager.handle_snapshot([make_item(1)])
        self.manager.handle_snapshot([make_item(1, body="更新")])

        self.assertEqual(len(self.windows), 1)
        self.assertEqual(self.windows[0].payloads[-1]["body"], "更新")

        # 系统通知消失时只隐藏横幅：只调用 request_dismiss，不删除系统通知。
        self.manager.handle_snapshot([])
        self.assertEqual(self.windows[0].dismiss_requests, 1)
        self.assertEqual(self.manager.visible_count, 0)

    def test_dismiss_all_hides_every_window(self) -> None:
        for native_id in (1, 2):
            self.manager.notify(make_item(native_id))

        self.manager.dismiss_all()
        self.assertEqual([window.dismiss_requests for window in self.windows], [1, 1])
        self.assertEqual(self.manager.visible_count, 0)

    def test_double_close_is_ignored(self) -> None:
        self.manager.notify(make_item(1))
        window = self.windows[0]

        window.request_dismiss()
        window.request_dismiss()
        self.assertEqual(self.manager.visible_count, 0)


class PolicyIntegrationTests(unittest.TestCase):
    """接入 NotifyPolicy 后的行为：免打扰、限流告示和静默按钮。"""

    def setUp(self) -> None:
        self.windows: list[FakeWindow] = []
        self.clock = FakeClock()
        self.policy = NotifyPolicy(
            burst_threshold=3,
            burst_window_s=10.0,
            burst_cooldown_s=60.0,
            clock=self.clock,
        )
        self.manager = ToastManager(
            self._factory,
            max_visible=3,
            gap=10,
            screen_mode="primary",
            policy=self.policy,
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

    @property
    def source(self) -> str:
        return source_key(make_item(1))

    @property
    def prompt_key(self) -> str:
        return f"{PROMPT_KEY_PREFIX}{self.source}"

    def _prompt_windows(self) -> list[FakeWindow]:
        return [
            window
            for window in self.windows
            if str(window.payload["id"]).startswith(PROMPT_KEY_PREFIX)
        ]

    # ---- 免打扰 ----

    def test_do_not_disturb_drops_new_notifications(self) -> None:
        self.policy.set_do_not_disturb(True)
        self.manager.handle_snapshot([make_item(1)])

        self.assertEqual(self.windows, [])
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

    def test_burst_replaces_banner_with_prompt(self) -> None:
        self.manager.handle_snapshot([make_item(1), make_item(2), make_item(3)])

        # 前两条正常展示，第三条触发限流，换成一条告示。
        self.assertEqual(self.manager.visible_count, 3)
        prompts = self._prompt_windows()
        self.assertEqual(len(prompts), 1)

        payload = prompts[0].payload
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

    def test_prompt_appears_only_once_per_source(self) -> None:
        self.manager.handle_snapshot([make_item(1), make_item(2), make_item(3)])
        self.manager.handle_snapshot(
            [make_item(native_id) for native_id in (1, 2, 3, 4, 5)]
        )

        self.assertEqual(len(self._prompt_windows()), 1)

    def test_updates_do_not_trigger_prompt(self) -> None:
        self.manager.handle_snapshot([make_item(1)])
        for index in range(5):
            self.manager.handle_snapshot([make_item(1, body=f"更新 {index}")])

        self.assertEqual(self._prompt_windows(), [])
        self.assertEqual(self.windows[0].payload["body"], "更新 4")

    def test_other_source_is_not_interrupted(self) -> None:
        other = AppInfo(app_id="other", name="邮件")
        self.manager.handle_snapshot(
            [make_item(1), make_item(2), make_item(3, app=other)]
        )

        self.assertEqual(self._prompt_windows(), [])
        self.assertEqual(self.manager.visible_count, 3)

    # ---- 告示按钮 ----

    def test_prompt_button_mutes_source(self) -> None:
        self.manager.handle_snapshot([make_item(1), make_item(2), make_item(3)])
        self._prompt_windows()[0].click_action("mute:30", self.prompt_key)

        self.assertEqual(self.actions, [(self.prompt_key, "mute:30")])
        self.assertTrue(self.policy.is_muted(self.source))
        self.assertEqual(self.policy.muted_remaining(self.source), 1800)

        # 静默期间该来源不再新增横幅：2 条横幅 + 1 条告示。
        self.manager.handle_snapshot(
            [make_item(native_id) for native_id in (1, 2, 3, 6)]
        )
        self.assertEqual(len(self.windows), 3)

    def test_prompt_button_drops_queued_items(self) -> None:
        policy = NotifyPolicy(
            burst_threshold=10, burst_window_s=10.0, clock=self.clock
        )
        manager = ToastManager(
            self._factory,
            max_visible=3,
            gap=10,
            screen_mode="primary",
            policy=policy,
        )
        manager.handle_snapshot([])
        manager.handle_snapshot([make_item(native_id) for native_id in (1, 2, 3, 4)])
        self.assertEqual(manager.queued_count, 1)

        policy.mute_source(self.source, 5)
        manager.handle_snapshot(
            [make_item(native_id) for native_id in (1, 2, 3, 4, 5)]
        )
        self.assertEqual(manager.queued_count, 0)

    def test_unknown_action_does_not_mute(self) -> None:
        self.manager.handle_snapshot([make_item(1), make_item(2), make_item(3)])
        self._prompt_windows()[0].click_action("close", self.prompt_key)

        self.assertEqual(self.actions, [(self.prompt_key, "close")])
        self.assertFalse(self.policy.is_muted(self.source))

    def test_action_on_normal_card_only_emits(self) -> None:
        self.manager.handle_snapshot([make_item(1)])
        self.windows[0].click_action("close", make_item(1).key)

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


if __name__ == "__main__":
    unittest.main()
