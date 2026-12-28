"""假通知源与轮询线程的单元测试。

轮询线程测试会创建 ``QApplication``，但不会显示任何窗口。
"""

from __future__ import annotations

import asyncio
import unittest

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from pyisland_toast.notifications.fake_source import FakeNotificationSource
from pyisland_toast.notifications.models import AppInfo, NotificationItem
from pyisland_toast.notifications.poller import NotificationPollThread
from pyisland_toast.notifications.source import (
    ACCESS_ALLOWED,
    ACCESS_DENIED,
    NotificationAccessError,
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


def run_until(predicate, timeout_ms: int = 5000) -> bool:
    """运行 Qt 事件循环直到条件成立或超时。"""
    loop = QEventLoop()
    checker = QTimer()
    checker.setInterval(50)
    result = {"ok": False}

    def check() -> None:
        if predicate():
            result["ok"] = True
            loop.quit()

    checker.timeout.connect(check)
    checker.start()
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    checker.stop()
    return result["ok"]


class FakeNotificationSourceTests(unittest.TestCase):
    def test_snapshot_returns_pushed_items(self) -> None:
        source = FakeNotificationSource([make_item(1)])
        source.push(make_item(2))

        snapshot = asyncio.run(source.fetch_snapshot())
        self.assertEqual({item.native_id for item in snapshot}, {1, 2})

    def test_remove_and_clear(self) -> None:
        source = FakeNotificationSource([make_item(1), make_item(2)])
        source.remove(make_item(1).key)
        self.assertEqual(len(asyncio.run(source.fetch_snapshot())), 1)

        source.clear()
        self.assertEqual(asyncio.run(source.fetch_snapshot()), [])

    def test_denied_status_raises_instead_of_empty_list(self) -> None:
        source = FakeNotificationSource([], status=ACCESS_DENIED)
        self.assertEqual(asyncio.run(source.get_access_status()), ACCESS_DENIED)
        with self.assertRaises(NotificationAccessError):
            asyncio.run(source.fetch_snapshot())

    def test_status_can_be_restored(self) -> None:
        source = FakeNotificationSource([], status=ACCESS_DENIED)
        source.set_status(ACCESS_ALLOWED)
        self.assertEqual(asyncio.run(source.fetch_snapshot()), [])


class NotificationPollThreadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = FakeNotificationSource()
        self.snapshots: list[list[NotificationItem]] = []
        self.failures: list[str] = []
        self.statuses: list[str] = []

    def _start(self, *, request_access: bool = True) -> NotificationPollThread:
        poller = NotificationPollThread(
            self.source,
            interval=0.5,
            request_access=request_access,
        )
        poller.snapshotReady.connect(self.snapshots.append)
        poller.failed.connect(self.failures.append)
        poller.accessChanged.connect(self.statuses.append)
        poller.start()
        self.addCleanup(self._stop, poller)
        return poller

    @staticmethod
    def _stop(poller: NotificationPollThread) -> None:
        poller.request_stop()
        poller.wait(3000)

    def test_baseline_snapshot_is_emitted_first(self) -> None:
        self._start()
        self.assertTrue(run_until(lambda: len(self.snapshots) >= 1))
        self.assertEqual(self.snapshots[0], [])
        self.assertEqual(self.statuses, [ACCESS_ALLOWED])

    def test_new_notification_appears_in_later_snapshot(self) -> None:
        self._start()
        self.assertTrue(run_until(lambda: len(self.snapshots) >= 1))

        item = make_item(1)
        self.source.push(item)
        self.assertTrue(
            run_until(
                lambda: any(
                    item.key in {i.key for i in snapshot}
                    for snapshot in self.snapshots[1:]
                )
            )
        )

    def test_denied_access_stops_without_snapshots(self) -> None:
        self.source.set_status(ACCESS_DENIED)
        poller = self._start()

        self.assertTrue(run_until(lambda: bool(self.failures)))
        self.assertEqual(self.snapshots, [])
        self.assertEqual(self.statuses, [ACCESS_DENIED])
        self.assertTrue(run_until(lambda: poller.isFinished()))

    def test_revoked_permission_stops_polling(self) -> None:
        self._start()
        self.assertTrue(run_until(lambda: len(self.snapshots) >= 1))

        self.source.set_status(ACCESS_DENIED)
        self.assertTrue(run_until(lambda: bool(self.failures)))
        self.assertIn(ACCESS_DENIED, self.statuses)

    def test_request_stop_ends_thread(self) -> None:
        poller = self._start()
        self.assertTrue(run_until(lambda: len(self.snapshots) >= 1))

        poller.request_stop()
        self.assertTrue(run_until(lambda: poller.isFinished(), timeout_ms=3000))


if __name__ == "__main__":
    unittest.main()
