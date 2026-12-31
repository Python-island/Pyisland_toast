"""通知模型与桥接 payload 的单元测试。"""

from __future__ import annotations

import unittest
from datetime import datetime

from pyisland_toast.notifications.models import (
    FALLBACK_TITLE,
    MAX_DURATION_MS,
    MIN_DURATION_MS,
    UNKNOWN_APP_NAME,
    AppInfo,
    NotificationItem,
    estimate_duration_ms,
    make_key,
)


def make_item(**overrides) -> NotificationItem:
    data = {
        "native_id": 42,
        "creation_time": "2026-12-28T06:30:00+00:00",
        "app": AppInfo(app_id="Microsoft.Test_8wekyb3d8bbwe!App", name="测试应用"),
        "title": "标题",
        "body": "正文",
    }
    data.update(overrides)
    return NotificationItem(**data)


class MakeKeyTests(unittest.TestCase):
    def test_key_contains_all_three_parts(self) -> None:
        key = make_key("app", 7, "2026-12-28T06:30:00+00:00")
        self.assertEqual(key, "app|7|2026-12-28T06:30:00+00:00")

    def test_same_inputs_give_same_key(self) -> None:
        self.assertEqual(make_key("a", 1, "t"), make_key("a", 1, "t"))

    def test_different_creation_time_gives_different_key(self) -> None:
        self.assertNotEqual(make_key("a", 1, "t1"), make_key("a", 1, "t2"))


class NotificationItemTests(unittest.TestCase):
    def test_key_is_generated_when_missing(self) -> None:
        item = make_item()
        self.assertEqual(
            item.key,
            make_key(item.app.app_id, item.native_id, item.creation_time),
        )

    def test_explicit_key_is_preserved(self) -> None:
        item = make_item(key="fixed-key")
        self.assertEqual(item.key, "fixed-key")

    def test_payload_contains_bridge_fields(self) -> None:
        item = make_item(
            app=AppInfo(app_id="app", name="微信", icon_data_url="data:image/png;base64,AAA"),
            sticky=True,
            duration_ms=6000,
        )
        payload = item.to_payload()

        self.assertEqual(payload["id"], item.key)
        self.assertEqual(payload["appName"], "微信")
        self.assertEqual(payload["title"], "标题")
        self.assertEqual(payload["body"], "正文")
        self.assertEqual(payload["icon"], "data:image/png;base64,AAA")
        self.assertEqual(payload["duration"], 6000)
        self.assertTrue(payload["sticky"])
        self.assertEqual(payload["actions"], [{"id": "close", "label": "关闭"}])
        self.assertTrue(payload["canRemove"])

    def test_payload_can_remove_only_for_real_notifications(self) -> None:
        self.assertTrue(make_item(native_id=42).to_payload()["canRemove"])
        # 本地生成的告示没有对应的系统通知，不允许删除。
        self.assertFalse(make_item(native_id=-1).to_payload()["canRemove"])

    def test_payload_uses_fallbacks_for_empty_text(self) -> None:
        payload = make_item(
            app=AppInfo(app_id="app", name=""),
            title="",
            body="",
        ).to_payload()

        self.assertEqual(payload["appName"], UNKNOWN_APP_NAME)
        self.assertEqual(payload["title"], FALLBACK_TITLE)
        self.assertEqual(payload["body"], "")
        self.assertEqual(payload["icon"], "")

    def test_timestamp_is_local_hh_mm(self) -> None:
        item = make_item(creation_time="2026-12-28T06:30:00+00:00")
        expected = (
            datetime.fromisoformat("2026-12-28T06:30:00+00:00")
            .astimezone()
            .strftime("%H:%M")
        )
        self.assertEqual(item.timestamp, expected)
        self.assertRegex(item.timestamp, r"^\d{2}:\d{2}$")

    def test_timestamp_handles_naive_and_invalid_values(self) -> None:
        self.assertEqual(make_item(creation_time="2026-12-28T06:30:00").timestamp, "06:30")
        self.assertEqual(make_item(creation_time="not-a-time").timestamp, "")

    def test_fingerprint_ignores_icon_and_duration(self) -> None:
        base = make_item()
        with_icon = make_item(
            app=AppInfo(app_id=base.app.app_id, name=base.app.name, icon_data_url="data:x"),
            duration_ms=9000,
        )
        self.assertEqual(base.fingerprint, with_icon.fingerprint)

    def test_fingerprint_changes_with_body(self) -> None:
        self.assertNotEqual(make_item().fingerprint, make_item(body="新正文").fingerprint)


class EstimateDurationTests(unittest.TestCase):
    def test_short_text_uses_base_duration(self) -> None:
        self.assertEqual(estimate_duration_ms("短标题", "短正文"), MIN_DURATION_MS)

    def test_longer_text_keeps_more_time(self) -> None:
        short = estimate_duration_ms("标题", "正文" * 5)
        long = estimate_duration_ms("标题", "正文" * 40)
        self.assertGreater(long, short)

    def test_duration_is_clamped(self) -> None:
        self.assertEqual(estimate_duration_ms("标" * 500, "文" * 500), MAX_DURATION_MS)
        self.assertGreaterEqual(estimate_duration_ms("", ""), MIN_DURATION_MS)


if __name__ == "__main__":
    unittest.main()
