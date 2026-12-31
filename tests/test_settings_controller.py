"""设置控制器的单元测试：改动立即生效，关闭窗口时才写盘。

策略和窗口管理器用假对象代替，只验证“改哪一项、作用到谁、什么时候写盘”。
"""

from __future__ import annotations

import json
import logging
import unittest

from pyisland_toast.config import AppConfig
from pyisland_toast.settings_controller import (
    SETTING_DISPLAY_SCREEN,
    SETTING_DO_NOT_DISTURB,
    SETTING_ENABLED,
    SETTING_PRIVACY_MODE,
    SettingsController,
)


def setUpModule() -> None:
    # 故意传非法值的用例会打 warning 日志，测试输出保持干净。
    logging.disable(logging.WARNING)


def tearDownModule() -> None:
    logging.disable(logging.NOTSET)


class FakePolicy:
    """记录调用并保存开关状态，接口和 NotifyPolicy 的设置器一致。"""

    def __init__(self) -> None:
        self.enabled = True
        self.do_not_disturb = False
        self.calls: list[tuple[str, object]] = []
        self.deferring_seen: list[bool] = []
        self.controller: SettingsController | None = None

    def _record(self, name: str, value: object) -> None:
        self.calls.append((name, value))
        if self.controller is not None:
            self.deferring_seen.append(self.controller.deferring)

    def set_enabled(self, enabled: bool) -> None:
        self._record("enabled", enabled)
        self.enabled = bool(enabled)

    def set_do_not_disturb(self, enabled: bool) -> None:
        self._record("dnd", enabled)
        self.do_not_disturb = bool(enabled)


class FakeManager:
    """记录隐私模式和屏幕策略的设置调用。"""

    def __init__(self) -> None:
        self.privacy_mode = False
        self.screen_mode = "cursor"
        self.calls: list[tuple[str, object]] = []

    def set_privacy_mode(self, enabled: bool) -> None:
        self.calls.append(("privacy", enabled))
        self.privacy_mode = bool(enabled)

    def set_screen_mode(self, mode: str) -> None:
        self.calls.append(("screen", mode))
        self.screen_mode = mode


class SettingsControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = AppConfig()
        self.policy = FakePolicy()
        self.manager = FakeManager()
        self.screen_state = {"mode": "cursor"}
        self.persisted: list[dict] = []
        self.controller = SettingsController(
            config_provider=lambda: self.config,
            policy=self.policy,
            manager=self.manager,
            screen_state=self.screen_state,
            persist=self._persist,
        )

    def _persist(self) -> None:
        self.persisted.append(json.loads(json.dumps(self.config.to_dict())))

    # ---- 立即生效 ----

    def test_apply_enabled_applies_immediately_without_persist(self) -> None:
        self.controller.apply(SETTING_ENABLED, False)

        self.assertFalse(self.policy.enabled)
        self.assertFalse(self.config.enabled)
        self.assertTrue(self.controller.dirty)
        self.assertEqual(self.persisted, [])

    def test_apply_do_not_disturb_syncs_config(self) -> None:
        self.controller.apply(SETTING_DO_NOT_DISTURB, True)

        self.assertTrue(self.policy.do_not_disturb)
        self.assertTrue(self.config.do_not_disturb)

    def test_apply_privacy_mode_reaches_manager(self) -> None:
        self.controller.apply(SETTING_PRIVACY_MODE, True)

        self.assertTrue(self.manager.privacy_mode)
        self.assertTrue(self.config.privacy_mode)

    def test_apply_display_screen_updates_state_and_manager(self) -> None:
        self.controller.apply(SETTING_DISPLAY_SCREEN, "primary")

        self.assertEqual(self.screen_state["mode"], "primary")
        self.assertEqual(self.manager.screen_mode, "primary")
        self.assertEqual(self.config.display_screen, "primary")

    # ---- 不合法输入 ----

    def test_invalid_display_screen_is_ignored(self) -> None:
        self.controller.apply(SETTING_DISPLAY_SCREEN, "bogus")

        self.assertEqual(self.screen_state["mode"], "cursor")
        self.assertEqual(self.manager.screen_mode, "cursor")
        self.assertFalse(self.controller.dirty)
        self.assertEqual(self.persisted, [])

    def test_unknown_setting_is_ignored(self) -> None:
        self.controller.apply("ignore_apps", ["微信"])

        self.assertEqual(self.policy.calls, [])
        self.assertEqual(self.manager.calls, [])
        self.assertFalse(self.controller.dirty)

    # ---- 延后写盘 ----

    def test_deferring_only_during_apply(self) -> None:
        self.policy.controller = self.controller

        self.controller.apply(SETTING_ENABLED, False)

        # 应用改动期间为真（此时策略信号触发的自动保存会被跳过），结束后恢复。
        self.assertEqual(self.policy.deferring_seen, [True])
        self.assertFalse(self.controller.deferring)

    def test_flush_persists_once_and_clears_dirty(self) -> None:
        self.controller.apply(SETTING_ENABLED, False)
        self.controller.apply(SETTING_PRIVACY_MODE, True)

        self.controller.flush()

        self.assertEqual(len(self.persisted), 1)
        self.assertFalse(self.persisted[0]["enabled"])
        self.assertTrue(self.persisted[0]["privacyMode"])
        self.assertFalse(self.controller.dirty)

        # 已经没有未写盘的改动，再关一次窗口不会重复写。
        self.controller.flush()
        self.assertEqual(len(self.persisted), 1)

    def test_flush_without_changes_does_nothing(self) -> None:
        self.controller.flush()

        self.assertEqual(self.persisted, [])

    def test_dirty_changed_signal(self) -> None:
        events: list[bool] = []
        self.controller.dirtyChanged.connect(events.append)

        self.controller.apply(SETTING_ENABLED, False)
        self.controller.apply(SETTING_ENABLED, False)
        self.controller.flush()

        # 只有第一次改动和写盘会发信号。
        self.assertEqual(events, [True, False])

    # ---- 配置下发 ----

    def test_config_json_matches_config_dict(self) -> None:
        self.assertEqual(
            json.loads(self.controller.config_json()),
            self.config.to_dict(),
        )

    def test_config_json_follows_reloaded_config(self) -> None:
        self.config = AppConfig(privacy_mode=True, display_screen="primary")

        data = json.loads(self.controller.config_json())

        self.assertTrue(data["privacyMode"])
        self.assertEqual(data["displayScreen"], "primary")


if __name__ == "__main__":
    unittest.main()
