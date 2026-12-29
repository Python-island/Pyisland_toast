"""启动自检的单元测试。

发送函数全部打桩：不会真的往 Windows 通知中心发通知，
也不会读取真实通知。
"""

from __future__ import annotations

import logging
import sys
import types
import unittest
from unittest import mock

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from pyisland_toast import startup_check
from pyisland_toast.notifications.models import AppInfo, NotificationItem
from pyisland_toast.startup_check import (
    POWERSHELL_APP_ID,
    STARTUP_APP_ID,
    STARTUP_APP_NAME,
    STARTUP_GROUP,
    STARTUP_TAG,
    STARTUP_TITLE,
    STATE_FAILED,
    STATE_IDLE,
    STATE_PASSED,
    STATE_PENDING,
    StartupSelfCheck,
    build_body,
    is_startup_item,
    new_token,
    relabel,
    send_startup_toast,
)

_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication([])
    # 故意失败的用例会打 warning 日志，测试输出保持干净。
    logging.disable(logging.WARNING)


def tearDownModule() -> None:
    logging.disable(logging.NOTSET)


def make_item(
    *,
    title: str = "别的通知",
    body: str = "",
    native_id: int = 7,
    app_id: str = "other.app",
) -> NotificationItem:
    return NotificationItem(
        native_id=native_id,
        creation_time="2026-12-29T10:00:00+00:00",
        app=AppInfo(app_id=app_id, name="其他应用"),
        title=title,
        body=body,
    )


def startup_item(token: str, native_id: int = 11) -> NotificationItem:
    return make_item(
        title=STARTUP_TITLE,
        body=build_body(token),
        native_id=native_id,
        app_id="unknown:11",
    )


def spin(timeout_ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()


def make_win11toast_stub(
    failing: tuple[str, ...] = (),
    *,
    clear_fails: bool = False,
) -> tuple[types.ModuleType, list, list]:
    """构造一个假的 win11toast 模块，记录 notify 和 clear_toast 的调用参数。"""
    module = types.ModuleType("win11toast")
    module.DEFAULT_APP_ID = "Python"
    calls: list[dict] = []
    clears: list[dict] = []

    def notify(**kwargs):
        calls.append(kwargs)
        if kwargs.get("app_id") in failing:
            raise OSError("app_id 未注册")

    def clear_toast(**kwargs):
        clears.append(kwargs)
        if clear_fails:
            raise OSError("清理失败")

    module.notify = notify
    module.clear_toast = clear_toast
    return module, calls, clears


class PureFunctionTests(unittest.TestCase):
    def test_build_body_contains_token(self) -> None:
        self.assertIn("A1B2", build_body("A1B2"))
        self.assertIn("自检码", build_body("A1B2"))

    def test_new_token_shape(self) -> None:
        token = new_token()
        self.assertEqual(len(token), 4)
        self.assertEqual(token, token.upper())
        int(token, 16)

    def test_is_startup_item(self) -> None:
        ours = startup_item("A1B2")
        self.assertTrue(is_startup_item(ours))
        self.assertTrue(is_startup_item(ours, "A1B2"))
        self.assertFalse(is_startup_item(ours, "C3D4"))
        # 标题对但正文里没有本次自检码：只补标签，不算自检通过
        self.assertFalse(is_startup_item(make_item(title=STARTUP_TITLE, body="正文"), "A1B2"))
        self.assertFalse(is_startup_item(make_item()))

    def test_relabel_rewrites_source_and_key(self) -> None:
        original = startup_item("A1B2")
        relabeled = relabel(original)

        self.assertEqual(relabeled.app.app_id, STARTUP_APP_ID)
        self.assertEqual(relabeled.app.name, STARTUP_APP_NAME)
        self.assertTrue(relabeled.key.startswith(f"{STARTUP_APP_ID}|"))
        self.assertEqual(relabeled.native_id, original.native_id)
        self.assertEqual(relabeled.title, original.title)
        # 原对象不受影响
        self.assertEqual(original.app.app_id, "unknown:11")

    def test_relabel_key_is_stable(self) -> None:
        self.assertEqual(relabel(startup_item("A1B2")).key, relabel(startup_item("A1B2")).key)


class SendStartupToastTests(unittest.TestCase):
    def test_uses_default_app_id_first(self) -> None:
        module, calls, clears = make_win11toast_stub()
        with mock.patch.dict(sys.modules, {"win11toast": module}):
            used = send_startup_toast("A1B2")

        self.assertEqual(used, "Python")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["title"], STARTUP_TITLE)
        self.assertIn("A1B2", calls[0]["body"])
        self.assertEqual(calls[0]["group"], STARTUP_GROUP)
        self.assertEqual(calls[0]["tag"], STARTUP_TAG)
        # 发送前先清掉上一次运行留下的启动通知
        self.assertEqual(clears, [{"app_id": "Python", "group": STARTUP_GROUP}])

    def test_clear_failure_does_not_block_send(self) -> None:
        module, calls, _clears = make_win11toast_stub(clear_fails=True)
        with mock.patch.dict(sys.modules, {"win11toast": module}):
            used = send_startup_toast("A1B2")

        self.assertEqual(used, "Python")
        self.assertEqual(len(calls), 1)

    def test_falls_back_to_powershell(self) -> None:
        module, calls, _clears = make_win11toast_stub(failing=("Python",))
        with mock.patch.dict(sys.modules, {"win11toast": module}):
            used = send_startup_toast("A1B2")

        self.assertEqual(used, POWERSHELL_APP_ID)
        self.assertEqual(len(calls), 2)

    def test_raises_when_all_candidates_fail(self) -> None:
        module, _calls, _clears = make_win11toast_stub(
            failing=("Python", POWERSHELL_APP_ID)
        )
        with mock.patch.dict(sys.modules, {"win11toast": module}):
            with self.assertRaises(RuntimeError):
                send_startup_toast("A1B2")


class StartupSelfCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sent_calls: list[str | None] = []

        def fake_send(token: str, *, app_id: str | None = None) -> str:
            self.sent_calls.append(app_id)
            return app_id or "Python"

        patcher = mock.patch.object(
            startup_check, "send_startup_toast", side_effect=fake_send
        )
        self.send_mock = patcher.start()
        self.addCleanup(patcher.stop)

        self.check = StartupSelfCheck(timeout_ms=150)
        self.addCleanup(self.check.cancel)

        self.sent: list[str] = []
        self.passed: list[str] = []
        self.failed: list[str] = []
        self.check.sent.connect(self.sent.append)
        self.check.passed.connect(self.passed.append)
        self.check.failed.connect(self.failed.append)

    def test_start_sends_and_becomes_pending(self) -> None:
        self.check.start()

        self.assertEqual(self.check.state, STATE_PENDING)
        self.assertTrue(self.check.token)
        self.assertEqual(self.sent, ["Python"])
        self.assertEqual(self.send_mock.call_args.args[0], self.check.token)
        self.assertTrue(self.check.is_pending)

    def test_start_is_idempotent(self) -> None:
        self.check.start()
        self.check.start()

        self.assertEqual(self.send_mock.call_count, 1)
        self.assertEqual(len(self.sent), 1)

    def test_feed_detects_own_toast_and_relabels(self) -> None:
        self.check.start()
        other = make_item()

        result = self.check.feed([other, startup_item(self.check.token)])

        self.assertEqual(self.check.state, STATE_PASSED)
        self.assertEqual(len(self.passed), 1)
        self.assertEqual(self.passed[0], result[1].key)
        self.assertIs(result[0], other)
        self.assertEqual(result[1].app.name, STARTUP_APP_NAME)

    def test_feed_after_passed_keeps_label_and_stays_quiet(self) -> None:
        self.check.start()
        first = self.check.feed([startup_item(self.check.token)])
        second = self.check.feed([startup_item(self.check.token)])

        self.assertEqual(len(self.passed), 1)
        self.assertEqual(first[0].key, second[0].key)
        self.assertEqual(second[0].app.name, STARTUP_APP_NAME)

    def test_feed_without_startup_items_is_transparent(self) -> None:
        self.check.start()
        items = [make_item(), make_item(native_id=8)]

        result = self.check.feed(items)

        self.assertEqual(result, items)
        self.assertEqual(self.check.state, STATE_PENDING)
        self.assertEqual(self.passed, [])

    def test_feed_before_start_only_relabels(self) -> None:
        result = self.check.feed([startup_item("A1B2")])

        self.assertEqual(self.check.state, STATE_IDLE)
        self.assertEqual(self.passed, [])
        self.assertEqual(result[0].app.name, STARTUP_APP_NAME)

    def test_other_token_does_not_pass(self) -> None:
        self.check.start()

        self.check.feed([startup_item("0000")])

        self.assertEqual(self.check.state, STATE_PENDING)
        self.assertEqual(self.passed, [])

    def test_send_failure_reports_failed(self) -> None:
        self.send_mock.side_effect = RuntimeError("没有可用的 app_id")

        self.check.start()

        self.assertEqual(self.check.state, STATE_FAILED)
        self.assertEqual(len(self.failed), 1)
        self.assertIn("发送启动通知失败", self.failed[0])
        self.assertEqual(self.sent, [])

    def test_timeout_reports_failed(self) -> None:
        self.check.start()
        spin(500)

        self.assertEqual(self.check.state, STATE_FAILED)
        self.assertEqual(len(self.failed), 1)
        self.assertIn("没有读回", self.failed[0])

    def test_passed_stops_timeout(self) -> None:
        self.check.start()
        self.check.feed([startup_item(self.check.token)])
        spin(400)

        self.assertEqual(self.check.state, STATE_PASSED)
        self.assertEqual(self.failed, [])

    def test_cancel_stops_timeout(self) -> None:
        self.check.start()
        self.check.cancel()
        spin(400)

        self.assertEqual(self.check.state, STATE_PENDING)
        self.assertEqual(self.failed, [])


if __name__ == "__main__":
    unittest.main()
