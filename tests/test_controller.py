"""监听控制器与托盘状态逻辑的单元测试。

控制器测试会创建 ``QApplication`` 并启动轮询线程，但不会显示任何窗口；
托盘测试只构造 ``TrayController``，不调用 ``show()``，不会往系统托盘放图标。
"""

from __future__ import annotations

import asyncio
import logging
import unittest

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from pyisland_toast.controller import (
    STATE_DENIED,
    STATE_ERROR,
    STATE_LISTENING,
    STATE_PAUSED,
    STATE_STARTING,
    STATE_STOPPED,
    LiveController,
)
from pyisland_toast.notifications.fake_source import FakeNotificationSource
from pyisland_toast.notifications.models import AppInfo, NotificationItem
from pyisland_toast.notifications.source import ACCESS_ALLOWED, ACCESS_DENIED
from pyisland_toast.tray import TrayController, build_icon, can_pause, status_text

APP = AppInfo(app_id="app", name="测试应用")
_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication([])
    # 故意失败的用例会打 warning 日志，测试输出保持干净。
    logging.disable(logging.WARNING)


def tearDownModule() -> None:
    logging.disable(logging.NOTSET)


def make_item(native_id: int) -> NotificationItem:
    return NotificationItem(
        native_id=native_id,
        creation_time="2026-12-29T06:30:00+00:00",
        app=APP,
        title=f"标题 {native_id}",
        body=f"正文 {native_id}",
    )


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


def spin(timeout_ms: int) -> None:
    """空转事件循环一段时间，用于确认“不会再发生某件事”。"""
    loop = QEventLoop()
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()


class FakeManager:
    """只实现控制器需要的两个方法。"""

    def __init__(self) -> None:
        self.snapshots: list[list[NotificationItem]] = []
        self.resets = 0

    def handle_snapshot(self, snapshot) -> None:
        self.snapshots.append(list(snapshot))

    def reset_baseline(self) -> None:
        self.resets += 1


class LiveControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = FakeNotificationSource()
        self.manager = FakeManager()
        self.states: list[tuple[str, str]] = []
        self.controller = LiveController(self.source, self.manager, interval=0.5)
        self.controller.statusChanged.connect(
            lambda state, detail: self.states.append((state, detail))
        )
        self.addCleanup(self.controller.stop)

    def _state_is(self, state: str):
        return lambda: self.controller.state == state

    def _start_and_wait(self) -> None:
        self.controller.start()
        self.assertTrue(run_until(self._state_is(STATE_LISTENING)))

    def test_start_reaches_listening_and_delivers_snapshot(self) -> None:
        self._start_and_wait()

        self.assertEqual(self.states[0][0], STATE_STARTING)
        self.assertTrue(run_until(lambda: len(self.manager.snapshots) >= 1))
        self.assertTrue(self.controller.is_running)

    def test_start_twice_keeps_single_poller(self) -> None:
        self._start_and_wait()
        poller = self.controller._poller

        self.controller.start()
        self.assertIs(self.controller._poller, poller)

    def test_pause_stops_polling(self) -> None:
        self._start_and_wait()
        self.assertTrue(run_until(lambda: len(self.manager.snapshots) >= 1))

        self.controller.pause()
        self.assertEqual(self.controller.state, STATE_PAUSED)
        self.assertFalse(self.controller.is_running)

        count = len(self.manager.snapshots)
        self.source.push(make_item(1))
        spin(1200)
        self.assertEqual(len(self.manager.snapshots), count)

    def test_resume_resets_baseline_and_restarts(self) -> None:
        self._start_and_wait()
        self.controller.pause()

        self.controller.resume()
        self.assertEqual(self.manager.resets, 1)
        self.assertTrue(run_until(self._state_is(STATE_LISTENING)))
        self.assertTrue(self.controller.is_running)

    def test_pause_when_already_stopped_only_updates_state(self) -> None:
        self.controller.pause()
        self.assertEqual(self.controller.state, STATE_PAUSED)
        self.assertFalse(self.controller.is_running)

    def test_denied_access_sets_denied_state(self) -> None:
        self.source.set_status(ACCESS_DENIED)
        self.controller.start()

        self.assertTrue(run_until(self._state_is(STATE_DENIED)))
        self.assertEqual(self.controller.detail, ACCESS_DENIED)
        self.assertEqual(self.manager.snapshots, [])

    def test_stop_sets_stopped_and_ends_thread(self) -> None:
        self._start_and_wait()

        self.controller.stop()
        self.assertEqual(self.controller.state, STATE_STOPPED)
        self.assertFalse(self.controller.is_running)

    def test_check_access_async_emits_status(self) -> None:
        results: list[str] = []
        self.controller.accessChecked.connect(results.append)

        self.controller.check_access_async()
        self.assertTrue(run_until(lambda: bool(results)))
        self.assertEqual(results[0], ACCESS_ALLOWED)

    def test_check_access_async_reports_failure(self) -> None:
        class BrokenSource:
            async def get_access_status(self) -> str:
                raise RuntimeError("boom")

            async def request_access(self) -> str:
                raise RuntimeError("boom")

            async def fetch_snapshot(self):
                return []

        controller = LiveController(BrokenSource(), self.manager, interval=0.5)
        self.addCleanup(controller.stop)
        results: list[str] = []
        controller.accessChecked.connect(results.append)

        controller.check_access_async()
        self.assertTrue(run_until(lambda: bool(results)))
        self.assertTrue(results[0].startswith("ERROR"))

    def test_snapshot_transform_applied_before_manager(self) -> None:
        seen: list[list[NotificationItem]] = []

        def transform(items: list[NotificationItem]) -> list[NotificationItem]:
            seen.append(list(items))
            return [make_item(99)]

        controller = LiveController(
            self.source,
            self.manager,
            interval=0.5,
            snapshot_transform=transform,
        )
        self.addCleanup(controller.stop)

        self.source.push(make_item(0))
        controller.start()
        self.assertTrue(run_until(lambda: len(self.manager.snapshots) >= 1))
        self.assertEqual(len(seen[0]), 1)
        self.assertEqual(self.manager.snapshots[0][0].native_id, 99)

    def test_snapshot_transform_failure_falls_back(self) -> None:
        def transform(items: list[NotificationItem]) -> list[NotificationItem]:
            raise RuntimeError("boom")

        controller = LiveController(
            self.source,
            self.manager,
            interval=0.5,
            snapshot_transform=transform,
        )
        self.addCleanup(controller.stop)

        self.source.push(make_item(0))
        controller.start()
        self.assertTrue(run_until(lambda: len(self.manager.snapshots) >= 1))
        self.assertEqual(len(self.manager.snapshots[0]), 1)
        self.assertEqual(self.manager.snapshots[0][0].native_id, 0)

    # ---- 删除系统通知 ----

    def test_request_remove_deletes_notification_from_source(self) -> None:
        self._start_and_wait()
        self.source.push(make_item(7))
        results: list[tuple[int, bool]] = []
        self.controller.removeFinished.connect(
            lambda native_id, ok: results.append((native_id, ok))
        )

        self.controller.request_remove(7)

        self.assertTrue(run_until(lambda: bool(results)))
        self.assertEqual(results, [(7, True)])
        self.assertEqual(asyncio.run(self.source.fetch_snapshot()), [])

    def test_request_remove_without_poller_reports_failure(self) -> None:
        results: list[tuple[int, bool]] = []
        self.controller.removeFinished.connect(
            lambda native_id, ok: results.append((native_id, ok))
        )

        self.controller.request_remove(7)

        self.assertEqual(results, [(7, False)])


class TrayTextTests(unittest.TestCase):
    def test_status_text(self) -> None:
        self.assertEqual(status_text(STATE_LISTENING), "正在监听通知")
        self.assertEqual(
            status_text(STATE_DENIED, "DENIED"),
            "未获得通知读取权限（DENIED）",
        )
        self.assertEqual(status_text("unknown-state"), "监听出错")

    def test_can_pause(self) -> None:
        self.assertTrue(can_pause(STATE_LISTENING))
        self.assertTrue(can_pause(STATE_STARTING))
        for state in (STATE_PAUSED, STATE_DENIED, STATE_ERROR, STATE_STOPPED):
            self.assertFalse(can_pause(state))

    def test_build_icon_is_usable(self) -> None:
        self.assertFalse(build_icon().isNull())


class TrayControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tray = TrayController()

    def test_set_state_updates_action_texts(self) -> None:
        self.tray.set_state(STATE_LISTENING)
        self.assertEqual(self.tray.status_action_text, "正在监听通知")
        self.assertEqual(self.tray.toggle_action_text, "暂停监听")

        self.tray.set_state(STATE_PAUSED)
        self.assertEqual(self.tray.status_action_text, "已暂停监听")
        self.assertEqual(self.tray.toggle_action_text, "继续监听")

        self.tray.set_state(STATE_DENIED, "DENIED")
        self.assertEqual(self.tray.toggle_action_text, "继续监听")

    def test_toggle_emits_pause_then_resume(self) -> None:
        events: list[str] = []
        self.tray.pauseRequested.connect(lambda: events.append("pause"))
        self.tray.resumeRequested.connect(lambda: events.append("resume"))

        self.tray.set_state(STATE_LISTENING)
        self.tray._toggle_action.trigger()
        self.tray.set_state(STATE_PAUSED)
        self.tray._toggle_action.trigger()

        self.assertEqual(events, ["pause", "resume"])

    def test_menu_actions_emit_signals(self) -> None:
        events: list[str] = []
        self.tray.checkAccessRequested.connect(lambda: events.append("check"))
        self.tray.openSettingsRequested.connect(lambda: events.append("settings"))
        self.tray.quitRequested.connect(lambda: events.append("quit"))

        self.tray._check_action.trigger()
        self.tray._settings_action.trigger()
        self.tray._quit_action.trigger()

        self.assertEqual(events, ["check", "settings", "quit"])

    def test_do_not_disturb_toggle_emits(self) -> None:
        events: list[bool] = []
        self.tray.doNotDisturbToggled.connect(events.append)

        self.tray._dnd_action.trigger()
        self.tray._dnd_action.trigger()

        self.assertEqual(events, [True, False])

    def test_set_do_not_disturb_syncs_without_signal(self) -> None:
        events: list[bool] = []
        self.tray.doNotDisturbToggled.connect(events.append)

        self.tray.set_do_not_disturb(True)

        self.assertTrue(self.tray.do_not_disturb)
        self.assertTrue(self.tray._dnd_action.isChecked())
        self.assertEqual(events, [])

    def test_do_not_disturb_action_text(self) -> None:
        self.assertEqual(self.tray.do_not_disturb_action_text, "免打扰")

    def test_reload_action_emits(self) -> None:
        events: list[str] = []
        self.tray.reloadConfigRequested.connect(lambda: events.append("reload"))

        self.tray._reload_action.trigger()

        self.assertEqual(events, ["reload"])
        self.assertEqual(self.tray.reload_action_text, "重新加载配置")

    def test_settings_action_emits(self) -> None:
        events: list[str] = []
        self.tray.settingsRequested.connect(lambda: events.append("settings"))

        self.tray._preferences_action.trigger()

        self.assertEqual(events, ["settings"])
        self.assertEqual(self.tray.settings_action_text, "设置…")


if __name__ == "__main__":
    unittest.main()
