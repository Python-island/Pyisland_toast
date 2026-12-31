"""本地 JSON 配置单元测试：读取、校验、保存、路径解析和应用到运行时。

全部用临时目录和假时间，不读写用户真实的配置文件。
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from pyisland_toast.config import (
    CONFIG_PATH_ENV,
    DEFAULT_BURST_COOLDOWN_S,
    DEFAULT_BURST_THRESHOLD,
    DEFAULT_BURST_WINDOW_S,
    AppConfig,
    config_path,
    describe,
    ensure_config_file,
    load_config,
    save_config,
)
from pyisland_toast.notifications.models import AppInfo, NotificationItem
from pyisland_toast.notify_policy import DECISION_IGNORED, NotifyPolicy
from pyisland_toast.windows.toast_manager import PRIVACY_TITLE, ToastManager

NOW = 1_700_000_000.0

_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication([])


def make_item(name: str = "微信") -> NotificationItem:
    return NotificationItem(
        native_id=1,
        creation_time="2026-12-31T10:00:00+00:00",
        app=AppInfo(app_id=f"app.{name}", name=name),
        title="标题",
        body="正文",
    )


class _FakeWindow(QObject):
    """实现 ManagedWindow 协议的最小假窗口。"""

    closed = Signal()
    contentResized = Signal(int, int)
    actionTriggered = Signal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self.payloads: list[dict] = []
        self.screen_modes: list[str] = []

    def present(self, payload: dict, duration_ms: int | None = None) -> None:
        self.payloads.append(dict(payload))
        self.contentResized.emit(60, 60)

    def request_dismiss(self) -> None:
        self.closed.emit()

    def set_stack_offset(self, offset: int, animate: bool = True) -> None:
        pass

    def set_screen(self, screen) -> None:
        pass

    def current_screen(self):
        return None

    def set_screen_mode(self, mode: str) -> None:
        self.screen_modes.append(mode)


class DefaultsTests(unittest.TestCase):
    def test_defaults(self) -> None:
        config = AppConfig()

        self.assertTrue(config.enabled)
        self.assertEqual(config.display_screen, "cursor")
        self.assertFalse(config.privacy_mode)
        self.assertEqual(config.ignore_apps, ())
        self.assertFalse(config.do_not_disturb)
        self.assertEqual(config.burst_threshold, DEFAULT_BURST_THRESHOLD)
        self.assertEqual(config.burst_window_s, DEFAULT_BURST_WINDOW_S)
        self.assertEqual(config.burst_cooldown_s, DEFAULT_BURST_COOLDOWN_S)
        self.assertEqual(config.muted_sources, {})


class FromDictTests(unittest.TestCase):
    def test_reads_every_field(self) -> None:
        config = AppConfig.from_dict(
            {
                "enabled": False,
                "displayScreen": "primary",
                "privacyMode": True,
                "ignoreApps": ["微信", " 邮件 "],
                "doNotDisturb": True,
                "burst": {
                    "threshold": 8,
                    "windowSeconds": 20,
                    "cooldownSeconds": 90,
                },
                "mutedSources": {"微信": NOW + 300},
            },
            now=NOW,
        )

        self.assertFalse(config.enabled)
        self.assertEqual(config.display_screen, "primary")
        self.assertTrue(config.privacy_mode)
        self.assertEqual(config.ignore_apps, ("微信", "邮件"))
        self.assertTrue(config.do_not_disturb)
        self.assertEqual(config.burst_threshold, 8)
        self.assertEqual(config.burst_window_s, 20.0)
        self.assertEqual(config.burst_cooldown_s, 90.0)
        self.assertEqual(config.muted_sources, {"微信": NOW + 300})

    def test_non_object_falls_back_to_defaults(self) -> None:
        config = AppConfig.from_dict(["不是对象"])  # type: ignore[arg-type]
        self.assertEqual(config, AppConfig())

    def test_invalid_types_fall_back(self) -> None:
        config = AppConfig.from_dict(
            {
                "enabled": "yes",
                "displayScreen": "left",
                "privacyMode": 1,
                "ignoreApps": "微信",
                "doNotDisturb": None,
                "burst": {"threshold": "多", "windowSeconds": [], "cooldownSeconds": {}},
            },
            now=NOW,
        )

        self.assertTrue(config.enabled)
        self.assertEqual(config.display_screen, "cursor")
        self.assertFalse(config.privacy_mode)
        self.assertEqual(config.ignore_apps, ())
        self.assertFalse(config.do_not_disturb)
        self.assertEqual(config.burst_threshold, DEFAULT_BURST_THRESHOLD)
        self.assertEqual(config.burst_window_s, DEFAULT_BURST_WINDOW_S)
        self.assertEqual(config.burst_cooldown_s, DEFAULT_BURST_COOLDOWN_S)

    def test_burst_numbers_are_clamped(self) -> None:
        config = AppConfig.from_dict(
            {"burst": {"threshold": 1, "windowSeconds": 0, "cooldownSeconds": -5}},
            now=NOW,
        )

        self.assertEqual(config.burst_threshold, 2)
        self.assertEqual(config.burst_window_s, 0.1)
        self.assertEqual(config.burst_cooldown_s, 0.1)

    def test_ignore_apps_drops_duplicates_and_non_strings(self) -> None:
        config = AppConfig.from_dict(
            {"ignoreApps": ["微信", "微信", 5, "", "  ", None]},
            now=NOW,
        )

        self.assertEqual(config.ignore_apps, ("微信",))

    def test_muted_sources_drops_expired_and_invalid(self) -> None:
        config = AppConfig.from_dict(
            {
                "mutedSources": {
                    "微信": NOW + 300,
                    "过期": NOW - 1,
                    "": NOW + 300,
                    "坏的": "明天",
                    "布尔": True,
                }
            },
            now=NOW,
        )

        self.assertEqual(config.muted_sources, {"微信": NOW + 300})

    def test_muted_sources_must_be_object(self) -> None:
        config = AppConfig.from_dict({"mutedSources": [1, 2, 3]}, now=NOW)
        self.assertEqual(config.muted_sources, {})


class RoundTripTests(unittest.TestCase):
    def test_to_dict_and_back(self) -> None:
        original = AppConfig(
            enabled=False,
            display_screen="primary",
            privacy_mode=True,
            ignore_apps=("微信",),
            do_not_disturb=True,
            burst_threshold=7,
            burst_window_s=15.0,
            burst_cooldown_s=45.0,
            muted_sources={"微信": NOW + 600},
        )

        restored = AppConfig.from_dict(original.to_dict(), now=NOW)

        self.assertEqual(restored, original)

    def test_to_dict_uses_json_field_names(self) -> None:
        data = AppConfig().to_dict()

        self.assertEqual(
            sorted(data),
            [
                "burst",
                "displayScreen",
                "doNotDisturb",
                "enabled",
                "ignoreApps",
                "mutedSources",
                "privacyMode",
            ],
        )
        self.assertEqual(
            sorted(data["burst"]), ["cooldownSeconds", "threshold", "windowSeconds"]
        )

    def test_active_mutes_filters_expired(self) -> None:
        config = AppConfig(muted_sources={"微信": NOW + 300, "过期": NOW - 1})
        self.assertEqual(config.active_mutes(now=NOW), {"微信": NOW + 300})


class FileTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "nested" / "config.json"

    def test_load_missing_file_returns_defaults(self) -> None:
        self.assertEqual(load_config(self.path), AppConfig())

    def test_load_invalid_json_returns_defaults(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("{ 不是 JSON", encoding="utf-8")

        self.assertEqual(load_config(self.path), AppConfig())

    def test_save_creates_parent_directory_and_round_trips(self) -> None:
        config = AppConfig(
            privacy_mode=True,
            ignore_apps=("微信",),
            muted_sources={"微信": NOW + 300},
        )

        saved = save_config(config, self.path)

        self.assertEqual(saved, self.path)
        self.assertTrue(self.path.exists())
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertTrue(raw["privacyMode"])
        self.assertEqual(raw["ignoreApps"], ["微信"])
        self.assertEqual(load_config(self.path, now=NOW), config)

    def test_save_does_not_leave_temp_file(self) -> None:
        save_config(AppConfig(), self.path)
        self.assertEqual(
            sorted(item.name for item in self.path.parent.iterdir()),
            ["config.json"],
        )

    def test_ensure_config_file_creates_once(self) -> None:
        config, path, created = ensure_config_file(self.path)

        self.assertTrue(created)
        self.assertEqual(path, self.path)
        self.assertEqual(config, AppConfig())
        self.assertTrue(self.path.exists())

        _, _, created_again = ensure_config_file(self.path)
        self.assertFalse(created_again)


class PathTests(unittest.TestCase):
    def test_env_override_wins(self) -> None:
        with mock.patch.dict(
            os.environ, {CONFIG_PATH_ENV: r"D:\tmp\my-config.json"}, clear=False
        ):
            self.assertEqual(config_path(), Path(r"D:\tmp\my-config.json"))

    def test_default_is_under_appdata(self) -> None:
        with mock.patch.dict(
            os.environ, {"APPDATA": r"C:\Users\test\AppData\Roaming"}, clear=True
        ):
            path = config_path()

        self.assertEqual(
            path,
            Path(r"C:\Users\test\AppData\Roaming") / "PyislandToast" / "config.json",
        )

    def test_falls_back_to_home_when_appdata_missing(self) -> None:
        with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\Users\test"}, clear=True):
            path = config_path()

        self.assertEqual(
            path,
            Path(r"C:\Users\test")
            / "AppData"
            / "Roaming"
            / "PyislandToast"
            / "config.json",
        )

    def test_last_resort_when_home_is_unknown(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            Path, "home", side_effect=RuntimeError("no home")
        ):
            path = config_path()

        self.assertEqual(path, Path.cwd() / "config.json")


class DescribeTests(unittest.TestCase):
    def test_summary_has_no_notification_content(self) -> None:
        config = AppConfig(
            privacy_mode=True,
            ignore_apps=("微信", "邮件"),
            muted_sources={"微信": time.time() + 300},
        )

        text = describe(config)

        self.assertIn("隐私=开", text)
        self.assertIn("忽略=2", text)
        self.assertIn("静默=1", text)
        self.assertNotIn("微信", text)


class ApplyConfigTests(unittest.TestCase):
    """``app.apply_config``：启动和“重新加载配置”共用的一段接线。"""

    def setUp(self) -> None:
        from pyisland_toast.app import apply_config

        self.apply_config = apply_config
        self.policy = NotifyPolicy(clock=lambda: 1000.0, mute_clock=lambda: 1000.0)
        self.windows: list[_FakeWindow] = []
        self.manager = ToastManager(
            self._factory,
            screen_mode="cursor",
            policy=self.policy,
        )
        self.screen_state = {"mode": "cursor"}
        self.mute_events: list[tuple[str, bool]] = []
        self.policy.muteChanged.connect(
            lambda key, muted: self.mute_events.append((key, muted))
        )

    def _factory(self) -> _FakeWindow:
        window = _FakeWindow()
        self.windows.append(window)
        return window

    def _apply(self, config: AppConfig) -> None:
        self.apply_config(
            config,
            policy=self.policy,
            manager=self.manager,
            screen_state=self.screen_state,
        )

    def test_applies_switches_and_limits(self) -> None:
        self._apply(
            AppConfig(
                enabled=False,
                display_screen="primary",
                privacy_mode=True,
                ignore_apps=("微信",),
                do_not_disturb=True,
                burst_threshold=7,
                burst_window_s=15.0,
                burst_cooldown_s=45.0,
            )
        )

        self.assertFalse(self.policy.enabled)
        self.assertTrue(self.policy.do_not_disturb)
        self.assertEqual(self.policy.ignored_apps, ("微信",))
        self.assertEqual(self.policy.burst_threshold, 7)
        self.assertEqual(self.policy.burst_window_s, 15.0)
        self.assertEqual(self.policy.burst_cooldown_s, 45.0)
        self.assertTrue(self.manager.privacy_mode)
        self.assertEqual(self.screen_state["mode"], "primary")

    def test_ignored_app_is_not_shown(self) -> None:
        self._apply(AppConfig(ignore_apps=("微信",)))

        self.assertEqual(self.policy.decide(make_item("微信")), DECISION_IGNORED)

    def test_privacy_mode_reaches_payload(self) -> None:
        self._apply(AppConfig(privacy_mode=True))
        self.manager.notify(make_item())

        self.assertEqual(self.windows[0].payloads[-1]["title"], PRIVACY_TITLE)
        self.assertEqual(self.windows[0].payloads[-1]["body"], "")

    def test_mutes_are_restored_without_signals(self) -> None:
        self._apply(AppConfig(muted_sources={"微信": 1000.0 + 300, "过期": 900.0}))

        self.assertEqual(self.policy.muted_sources(), {"微信": 1300.0})
        # 启动时恢复静默不发信号，避免把配置反复写回文件。
        self.assertEqual(self.mute_events, [])

    def test_screen_mode_reaches_existing_windows(self) -> None:
        self.manager.notify(make_item())
        self._apply(AppConfig(display_screen="primary"))

        self.assertEqual(self.windows[0].screen_modes[-1], "primary")


class PersistTests(unittest.TestCase):
    """免打扰和临时静默要能写回配置文件并在重启后读回来。"""

    def test_policy_state_round_trips_through_file(self) -> None:
        from pyisland_toast.app import sync_config_from_policy

        policy = NotifyPolicy(clock=lambda: 1000.0, mute_clock=lambda: 1000.0)
        policy.set_do_not_disturb(True)
        policy.mute_source("微信", 5)

        config = AppConfig()
        sync_config_from_policy(config, policy)

        self.assertTrue(config.do_not_disturb)
        self.assertEqual(config.muted_sources, {"微信": 1300.0})

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            save_config(config, path)
            restored = load_config(path, now=1000.0)

        self.assertTrue(restored.do_not_disturb)
        self.assertEqual(restored.muted_sources, {"微信": 1300.0})


if __name__ == "__main__":
    unittest.main()
