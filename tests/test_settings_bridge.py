"""设置窗口桥接对象的单元测试。

只测信号转发，不需要窗口、事件循环和 WebEngine。
"""

from __future__ import annotations

import unittest

from pyisland_toast.bridge import SettingsBridge


class SettingsBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bridge = SettingsBridge()

    def test_frontend_ready_emits(self) -> None:
        events: list[bool] = []
        self.bridge.frontendReady.connect(lambda: events.append(True))

        self.bridge.frontend_ready()

        self.assertEqual(events, [True])

    def test_switch_slots_emit_bool(self) -> None:
        received: dict[str, object] = {}
        self.bridge.enabledChanged.connect(
            lambda value: received.__setitem__("enabled", value)
        )
        self.bridge.doNotDisturbChanged.connect(
            lambda value: received.__setitem__("dnd", value)
        )
        self.bridge.privacyModeChanged.connect(
            lambda value: received.__setitem__("privacy", value)
        )

        self.bridge.set_enabled(1)
        self.bridge.set_do_not_disturb(True)
        self.bridge.set_privacy_mode(False)

        self.assertEqual(received, {"enabled": True, "dnd": True, "privacy": False})
        # 前端传过来的可能是数字，统一转成布尔再发出去。
        self.assertIsInstance(received["enabled"], bool)

    def test_display_screen_emits_text(self) -> None:
        received: list[str] = []
        self.bridge.displayScreenChanged.connect(received.append)

        self.bridge.set_display_screen("primary")

        self.assertEqual(received, ["primary"])

    def test_request_close_emits(self) -> None:
        events: list[bool] = []
        self.bridge.closeRequested.connect(lambda: events.append(True))

        self.bridge.request_close()

        self.assertEqual(events, [True])

    def test_config_loaded_carries_text(self) -> None:
        received: list[str] = []
        self.bridge.configLoaded.connect(received.append)

        self.bridge.configLoaded.emit('{"enabled": false}')

        self.assertEqual(received, ['{"enabled": false}'])


if __name__ == "__main__":
    unittest.main()
