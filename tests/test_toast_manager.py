"""ToastManager 单元测试：使用不依赖 WebEngine 的假窗口。

验证基线、排队、堆叠偏移、关闭补位、原地更新和仅隐藏横幅的关闭语义。
"""

from __future__ import annotations

import unittest

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from pyisland_toast.notifications.models import AppInfo, NotificationItem
from pyisland_toast.windows.toast_manager import ToastManager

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


class FakeWindow(QObject):
    """实现 ManagedWindow 协议的假窗口，记录管理器的每一次调用。"""

    closed = Signal()
    contentResized = Signal(int, int)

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

    def resize_content(self, height: int) -> None:
        self._height = height
        self.contentResized.emit(height, height)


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


if __name__ == "__main__":
    unittest.main()
