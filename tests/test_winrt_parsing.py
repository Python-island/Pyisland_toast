"""WinRT 通知解析函数的单元测试。

使用纯 Python 假对象，不导入 winrt，也不读取真实系统通知。
"""

from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from pyisland_toast.notifications.models import FALLBACK_TITLE, UNKNOWN_APP_NAME
from pyisland_toast.notifications.source import ACCESS_ALLOWED, ACCESS_DENIED
from pyisland_toast.notifications.winrt_source import (
    WinRTNotificationSource,
    extract_app,
    extract_texts,
    parse_notification,
)


class StubElement:
    def __init__(self, text: str) -> None:
        self.text = text


class StubBinding:
    def __init__(self, texts: list[str]) -> None:
        self._texts = texts

    def get_text_elements(self) -> list[StubElement]:
        return [StubElement(text) for text in self._texts]


class StubVisual:
    def __init__(self, binding: StubBinding | None) -> None:
        self._binding = binding

    def get_binding(self, name: str) -> StubBinding | None:
        if name == "ToastGeneric":
            return self._binding
        return None


class StubToast:
    def __init__(self, binding: StubBinding | None) -> None:
        self.visual = StubVisual(binding)


class StubDisplayInfo:
    def __init__(self, name: str | None = None, *, raise_on_name: bool = False) -> None:
        self._name = name
        self._raise_on_name = raise_on_name

    @property
    def display_name(self) -> str:
        if self._raise_on_name:
            raise OSError(22, "尚未实现")
        return self._name or ""


class StubAppInfo:
    def __init__(
        self,
        *,
        aumid: str | None = None,
        package_family_name: str | None = None,
        display_info: StubDisplayInfo | None = None,
        raise_on_display_info: bool = False,
    ) -> None:
        self.app_user_model_id = aumid
        self.package_family_name = package_family_name
        self._display_info = display_info
        self._raise_on_display_info = raise_on_display_info

    @property
    def display_info(self) -> StubDisplayInfo | None:
        if self._raise_on_display_info:
            raise OSError(22, "尚未实现")
        return self._display_info


class StubNotice:
    def __init__(
        self,
        notice_id: int = 1,
        app_info: StubAppInfo | None = None,
        texts: list[str] | None = None,
        creation_time: datetime | None = None,
    ) -> None:
        self.id = notice_id
        self.app_info = app_info if app_info is not None else StubAppInfo(aumid="app!id")
        binding = StubBinding(texts) if texts is not None else None
        self.notification = StubToast(binding)
        self.creation_time = creation_time or datetime(2026, 12, 28, 6, 30, tzinfo=timezone.utc)


class ExtractAppTests(unittest.TestCase):
    def test_reads_aumid_and_display_name(self) -> None:
        notice = StubNotice(
            app_info=StubAppInfo(
                aumid="Microsoft.Test_8wekyb3d8bbwe!App",
                display_info=StubDisplayInfo("测试应用"),
            )
        )
        identity = extract_app(notice)
        self.assertEqual(identity.app_id, "Microsoft.Test_8wekyb3d8bbwe!App")
        self.assertEqual(identity.name, "测试应用")

    def test_falls_back_to_package_family_name(self) -> None:
        notice = StubNotice(
            app_info=StubAppInfo(
                aumid=None,
                package_family_name="Microsoft.Test_8wekyb3d8bbwe",
                display_info=StubDisplayInfo("测试应用"),
            )
        )
        self.assertEqual(extract_app(notice).app_id, "Microsoft.Test_8wekyb3d8bbwe")

    def test_display_name_error_falls_back_to_app_id(self) -> None:
        notice = StubNotice(
            app_info=StubAppInfo(
                aumid="app!id",
                display_info=StubDisplayInfo(raise_on_name=True),
            )
        )
        identity = extract_app(notice)
        self.assertEqual(identity.app_id, "app!id")
        self.assertEqual(identity.name, "app!id")

    def test_display_info_error_keeps_app_id(self) -> None:
        notice = StubNotice(
            app_info=StubAppInfo(aumid="app!id", raise_on_display_info=True)
        )
        identity = extract_app(notice)
        self.assertEqual(identity.app_id, "app!id")
        self.assertIsNone(identity.display_info)

    def test_broken_app_info_degrades_to_unknown(self) -> None:
        class BrokenNotice:
            id = 5

            @property
            def app_info(self):
                raise OSError(22, "尚未实现")

        identity = extract_app(BrokenNotice())
        self.assertEqual(identity.app_id, "")
        self.assertEqual(identity.name, UNKNOWN_APP_NAME)


class ExtractTextsTests(unittest.TestCase):
    def test_returns_text_nodes(self) -> None:
        notice = StubNotice(texts=["标题", "正文一", "正文二"])
        self.assertEqual(extract_texts(notice), ["标题", "正文一", "正文二"])

    def test_missing_binding_returns_empty_list(self) -> None:
        self.assertEqual(extract_texts(StubNotice(texts=None)), [])

    def test_blank_text_nodes_are_dropped(self) -> None:
        notice = StubNotice(texts=["标题", "   ", ""])
        self.assertEqual(extract_texts(notice), ["标题"])


class ParseNotificationTests(unittest.TestCase):
    def test_first_text_is_title_rest_is_body(self) -> None:
        item = parse_notification(StubNotice(texts=["标题", "正文一", "正文二"]))
        self.assertEqual(item.title, "标题")
        self.assertEqual(item.body, "正文一\n正文二")

    def test_only_title_gives_empty_body(self) -> None:
        item = parse_notification(StubNotice(texts=["只有标题"]))
        self.assertEqual(item.title, "只有标题")
        self.assertEqual(item.body, "")

    def test_missing_binding_uses_fallback_title(self) -> None:
        item = parse_notification(StubNotice(texts=None))
        self.assertEqual(item.title, FALLBACK_TITLE)
        self.assertEqual(item.body, "")

    def test_creation_time_is_iso_string_in_key(self) -> None:
        notice = StubNotice(notice_id=7, texts=["标题"])
        item = parse_notification(notice)
        self.assertEqual(item.native_id, 7)
        self.assertEqual(item.creation_time, notice.creation_time.isoformat())
        self.assertIn(notice.creation_time.isoformat(), item.key)

    def test_unknown_app_id_is_scoped_by_notification_id(self) -> None:
        class BrokenAppInfoNotice:
            id = 9
            creation_time = datetime(2026, 12, 28, 6, 30, tzinfo=timezone.utc)
            notification = StubToast(StubBinding(["标题"]))

            @property
            def app_info(self):
                raise OSError(22, "尚未实现")

        item = parse_notification(BrokenAppInfoNotice())
        self.assertEqual(item.app.app_id, "unknown:9")
        self.assertEqual(item.app.name, UNKNOWN_APP_NAME)

    def test_icon_data_url_is_passed_through(self) -> None:
        item = parse_notification(
            StubNotice(texts=["标题"]),
            icon_data_url="data:image/png;base64,AAA",
        )
        self.assertEqual(item.to_payload()["icon"], "data:image/png;base64,AAA")

    def test_duration_is_estimated_from_text(self) -> None:
        short = parse_notification(StubNotice(texts=["短"]))
        long = parse_notification(StubNotice(texts=["标题", "正文" * 40]))
        self.assertGreater(long.duration_ms, short.duration_ms)


class RemoveNotificationTests(unittest.TestCase):
    """删除系统通知：只用假 listener，不读取也不删除真实的系统通知。"""

    @staticmethod
    def _source(status: str, listener) -> WinRTNotificationSource:
        source = WinRTNotificationSource()

        async def get_access_status() -> str:
            return status

        source.get_access_status = get_access_status  # type: ignore[method-assign]
        source._get_listener = lambda: listener  # type: ignore[method-assign]
        return source

    def test_removes_by_native_id(self) -> None:
        removed: list[int] = []
        listener = SimpleNamespace(remove_notification=removed.append)
        source = self._source(ACCESS_ALLOWED, listener)

        self.assertTrue(asyncio.run(source.remove_notification(7)))
        self.assertEqual(removed, [7])

    def test_denied_access_does_not_touch_listener(self) -> None:
        removed: list[int] = []
        listener = SimpleNamespace(remove_notification=removed.append)
        source = self._source(ACCESS_DENIED, listener)

        self.assertFalse(asyncio.run(source.remove_notification(7)))
        self.assertEqual(removed, [])

    def test_listener_error_reports_failure(self) -> None:
        def boom(_native_id: int) -> None:
            raise OSError(22, "尚未实现")

        source = self._source(ACCESS_ALLOWED, SimpleNamespace(remove_notification=boom))

        self.assertFalse(asyncio.run(source.remove_notification(7)))


if __name__ == "__main__":
    unittest.main()
