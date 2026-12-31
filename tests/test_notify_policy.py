"""通知策略单元测试：总开关、免打扰、忽略应用、同来源限流和临时静默。

用假时钟驱动，不依赖真实时间，也不会发任何通知。
"""

from __future__ import annotations

import unittest

from PySide6.QtWidgets import QApplication

from pyisland_toast.notifications.models import AppInfo, NotificationItem
from pyisland_toast.notify_policy import (
    DECISION_BURST,
    DECISION_IGNORED,
    DECISION_MUTED,
    DECISION_QUIET,
    DECISION_SHOW,
    MUTE_CHOICES,
    NotifyPolicy,
    source_key,
)

_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication([])


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_item(
    native_id: int = 1,
    *,
    name: str = "微信",
    app_id: str | None = None,
    body: str = "正文",
) -> NotificationItem:
    return NotificationItem(
        native_id=native_id,
        creation_time="2026-12-31T10:00:00+00:00",
        app=AppInfo(app_id=app_id if app_id is not None else f"app.{name}", name=name),
        title=f"标题 {native_id}",
        body=body,
    )


def make_policy(clock: FakeClock, **overrides) -> NotifyPolicy:
    options = {
        "burst_threshold": 3,
        "burst_window_s": 10.0,
        "burst_cooldown_s": 60.0,
        "clock": clock,
        # 静默到期时刻用同一个假时钟，测试里可以随意拨时间。
        "mute_clock": clock,
    }
    options.update(overrides)
    return NotifyPolicy(**options)


class SourceKeyTests(unittest.TestCase):
    def test_prefers_app_name(self) -> None:
        self.assertEqual(source_key(make_item()), "微信")

    def test_falls_back_to_app_id(self) -> None:
        item = make_item(app_id="unknown:5", name="")
        self.assertEqual(source_key(item), "unknown:5")

    def test_unknown_when_nothing_available(self) -> None:
        item = make_item(app_id="", name="")
        self.assertEqual(source_key(item), "unknown")

    def test_package_less_notifications_share_one_key(self) -> None:
        first = make_item(1, name="未知应用", app_id="unknown:1")
        second = make_item(2, name="未知应用", app_id="unknown:2")
        self.assertEqual(source_key(first), source_key(second))


class DoNotDisturbTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.policy = make_policy(self.clock)
        self.changes: list[bool] = []
        self.policy.doNotDisturbChanged.connect(self.changes.append)

    def test_suppresses_everything(self) -> None:
        self.policy.set_do_not_disturb(True)

        self.assertTrue(self.policy.do_not_disturb)
        self.assertEqual(self.policy.decide(make_item(1)), DECISION_QUIET)
        self.assertEqual(self.policy.decide(make_item(2)), DECISION_QUIET)
        self.assertEqual(self.changes, [True])

    def test_turning_off_restores(self) -> None:
        self.policy.set_do_not_disturb(True)
        self.policy.set_do_not_disturb(False)

        self.assertFalse(self.policy.do_not_disturb)
        self.assertEqual(self.policy.decide(make_item(1)), DECISION_SHOW)
        self.assertEqual(self.changes, [True, False])

    def test_same_value_does_not_reemit(self) -> None:
        self.policy.set_do_not_disturb(True)
        self.policy.set_do_not_disturb(True)

        self.assertEqual(self.changes, [True])

    def test_dnd_does_not_count_towards_burst(self) -> None:
        self.policy.set_do_not_disturb(True)
        for native_id in (1, 2, 3, 4):
            self.policy.decide(make_item(native_id))

        self.policy.set_do_not_disturb(False)
        self.assertEqual(self.policy.decide(make_item(5)), DECISION_SHOW)


class BurstTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.policy = make_policy(self.clock)
        self.bursts: list[tuple[str, str, int]] = []
        self.policy.burstDetected.connect(
            lambda key, name, count: self.bursts.append((key, name, count))
        )

    def test_below_threshold_shows(self) -> None:
        self.assertEqual(self.policy.decide(make_item(1)), DECISION_SHOW)
        self.assertEqual(self.policy.decide(make_item(2)), DECISION_SHOW)
        self.assertEqual(self.bursts, [])

    def test_threshold_triggers_burst_once(self) -> None:
        self.policy.decide(make_item(1))
        self.policy.decide(make_item(2))
        decision = self.policy.decide(make_item(3))

        self.assertEqual(decision, DECISION_BURST)
        self.assertEqual(self.bursts, [("微信", "微信", 3)])

    def test_latched_source_stays_suppressed_without_new_prompt(self) -> None:
        for native_id in (1, 2, 3):
            self.policy.decide(make_item(native_id))

        self.assertEqual(self.policy.decide(make_item(4)), DECISION_BURST)
        self.assertEqual(self.policy.decide(make_item(5)), DECISION_BURST)
        self.assertEqual(len(self.bursts), 1)

    def test_window_expiry_resets_counter(self) -> None:
        self.policy.decide(make_item(1))
        self.policy.decide(make_item(2))
        self.clock.advance(11)

        self.assertEqual(self.policy.decide(make_item(3)), DECISION_SHOW)
        self.assertEqual(self.bursts, [])

    def test_cooldown_releases_latch(self) -> None:
        for native_id in (1, 2, 3):
            self.policy.decide(make_item(native_id))

        self.clock.advance(61)
        self.assertEqual(self.policy.decide(make_item(4)), DECISION_SHOW)

    def test_can_burst_again_after_cooldown(self) -> None:
        for native_id in (1, 2, 3):
            self.policy.decide(make_item(native_id))
        self.clock.advance(61)

        self.policy.decide(make_item(4))
        self.policy.decide(make_item(5))
        self.assertEqual(self.policy.decide(make_item(6)), DECISION_BURST)
        self.assertEqual(len(self.bursts), 2)

    def test_updates_are_not_counted(self) -> None:
        for _ in range(6):
            decision = self.policy.decide(make_item(1, body="进度更新"), count=False)

        self.assertEqual(decision, DECISION_SHOW)
        self.assertEqual(self.bursts, [])

    def test_other_sources_are_not_affected(self) -> None:
        self.policy.decide(make_item(1))
        self.policy.decide(make_item(2))
        self.assertEqual(self.policy.decide(make_item(3, name="邮件")), DECISION_SHOW)

        self.assertEqual(self.policy.decide(make_item(4)), DECISION_BURST)
        self.assertEqual(self.bursts, [("微信", "微信", 3)])

    def test_package_less_notifications_burst_together(self) -> None:
        self.policy.decide(make_item(1, name="未知应用", app_id="unknown:1"))
        self.policy.decide(make_item(2, name="未知应用", app_id="unknown:2"))
        decision = self.policy.decide(
            make_item(3, name="未知应用", app_id="unknown:3")
        )

        self.assertEqual(decision, DECISION_BURST)
        self.assertEqual(self.bursts, [("未知应用", "未知应用", 3)])

    def test_threshold_is_clamped_to_two(self) -> None:
        policy = make_policy(self.clock, burst_threshold=1)
        self.assertEqual(policy.burst_threshold, 2)


class MuteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.policy = make_policy(self.clock)
        self.mutes: list[tuple[str, bool]] = []
        self.policy.muteChanged.connect(
            lambda key, muted: self.mutes.append((key, muted))
        )

    def test_mute_suppresses_source(self) -> None:
        self.policy.mute_source("微信", 5)

        self.assertTrue(self.policy.is_muted("微信"))
        self.assertEqual(self.policy.muted_remaining("微信"), 300)
        self.assertEqual(self.policy.decide(make_item(1)), DECISION_MUTED)
        self.assertEqual(self.mutes, [("微信", True)])

    def test_mute_only_affects_one_source(self) -> None:
        self.policy.mute_source("微信", 5)

        self.assertEqual(self.policy.decide(make_item(1, name="邮件")), DECISION_SHOW)

    def test_mute_expires(self) -> None:
        self.policy.mute_source("微信", 5)
        self.clock.advance(301)

        self.assertFalse(self.policy.is_muted("微信"))
        self.assertEqual(self.policy.muted_remaining("微信"), 0)
        self.assertEqual(self.policy.decide(make_item(1)), DECISION_SHOW)
        self.assertEqual(self.mutes, [("微信", True), ("微信", False)])

    def test_unmute_restores_immediately(self) -> None:
        self.policy.mute_source("微信", 60)
        self.policy.unmute_source("微信")

        self.assertEqual(self.policy.decide(make_item(1)), DECISION_SHOW)
        self.assertEqual(self.mutes, [("微信", True), ("微信", False)])

    def test_unmute_unknown_source_is_harmless(self) -> None:
        self.policy.unmute_source("不存在")
        self.assertEqual(self.mutes, [])

    def test_mute_clears_burst_latch(self) -> None:
        for native_id in (1, 2, 3):
            self.policy.decide(make_item(native_id))

        self.policy.mute_source("微信", 5)
        self.policy.unmute_source("微信")

        # 静默期间计数和打断状态都已清空，恢复后不会立刻又被拦下。
        self.assertEqual(self.policy.decide(make_item(4)), DECISION_SHOW)

    def test_minutes_are_clamped(self) -> None:
        self.policy.mute_source("微信", 0)
        self.assertEqual(self.policy.muted_remaining("微信"), 60)

    def test_reset_clears_mutes_and_counters(self) -> None:
        self.policy.mute_source("微信", 60)
        self.policy.decide(make_item(1, name="邮件"))
        self.policy.reset()

        self.assertEqual(self.policy.decide(make_item(2)), DECISION_SHOW)
        self.assertEqual(self.policy.decide(make_item(3, name="邮件")), DECISION_SHOW)
        self.assertEqual(self.mutes, [("微信", True), ("微信", False)])


class EnabledTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.policy = make_policy(self.clock)
        self.changes: list[bool] = []
        self.policy.enabledChanged.connect(self.changes.append)

    def test_enabled_by_default(self) -> None:
        self.assertTrue(self.policy.enabled)
        self.assertEqual(self.policy.decide(make_item(1)), DECISION_SHOW)

    def test_disabled_suppresses_everything(self) -> None:
        self.policy.set_enabled(False)

        self.assertFalse(self.policy.enabled)
        self.assertEqual(self.policy.decide(make_item(1)), DECISION_QUIET)
        self.assertEqual(self.policy.decide(make_item(2)), DECISION_QUIET)
        self.assertEqual(self.changes, [False])

    def test_same_value_does_not_reemit(self) -> None:
        self.policy.set_enabled(True)
        self.assertEqual(self.changes, [])

    def test_disabled_does_not_count_towards_burst(self) -> None:
        self.policy.set_enabled(False)
        for native_id in (1, 2, 3, 4):
            self.policy.decide(make_item(native_id))

        self.policy.set_enabled(True)
        self.assertEqual(self.policy.decide(make_item(5)), DECISION_SHOW)


class IgnoredAppsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.policy = make_policy(self.clock)

    def test_ignored_app_is_suppressed(self) -> None:
        self.policy.set_ignored_apps(["微信"])
        self.assertEqual(self.policy.decide(make_item(1)), DECISION_IGNORED)

    def test_match_ignores_case_and_spaces(self) -> None:
        self.policy.set_ignored_apps(["  WeChat  "])
        self.assertEqual(self.policy.decide(make_item(1, name="wechat")), DECISION_IGNORED)

    def test_other_apps_still_show(self) -> None:
        self.policy.set_ignored_apps(["微信"])
        self.assertEqual(self.policy.decide(make_item(1, name="邮件")), DECISION_SHOW)

    def test_app_id_is_matched_too(self) -> None:
        self.policy.set_ignored_apps(["app.微信"])
        self.assertEqual(self.policy.decide(make_item(1)), DECISION_IGNORED)

    def test_updates_are_also_ignored(self) -> None:
        self.policy.set_ignored_apps(["微信"])
        self.assertEqual(
            self.policy.decide(make_item(1), count=False), DECISION_IGNORED
        )

    def test_ignored_apps_do_not_count_towards_burst(self) -> None:
        self.policy.set_ignored_apps(["微信"])
        for native_id in (1, 2, 3, 4):
            self.policy.decide(make_item(native_id))

        self.policy.set_ignored_apps([])
        self.assertEqual(self.policy.decide(make_item(5)), DECISION_SHOW)

    def test_ignored_apps_keeps_original_names(self) -> None:
        self.policy.set_ignored_apps(["微信", " 邮件 ", "微信", ""])
        self.assertEqual(self.policy.ignored_apps, ("微信", "邮件"))


class MutePersistenceTests(unittest.TestCase):
    """静默要能写进配置文件，所以到期时刻是绝对时间。"""

    def setUp(self) -> None:
        self.clock = FakeClock()
        self.policy = make_policy(self.clock)
        self.mutes: list[tuple[str, bool]] = []
        self.policy.muteChanged.connect(
            lambda key, muted: self.mutes.append((key, muted))
        )

    def test_mute_source_until_uses_absolute_expiry(self) -> None:
        self.policy.mute_source_until("微信", self.clock.now + 120)

        self.assertTrue(self.policy.is_muted("微信"))
        self.assertEqual(self.policy.muted_remaining("微信"), 120)

    def test_muted_sources_returns_active_only(self) -> None:
        self.policy.mute_source_until("微信", 1120.0)
        self.policy.mute_source_until("邮件", 1030.0)
        self.clock.advance(60)

        self.assertEqual(self.policy.muted_sources(), {"微信": 1120.0})
        self.assertIn(("邮件", False), self.mutes)

    def test_restore_mutes_replaces_and_drops_expired(self) -> None:
        self.policy.mute_source("邮件", 5)
        self.policy.restore_mutes(
            {"微信": self.clock.now + 300, "旧的": self.clock.now - 10}
        )

        self.assertEqual(self.policy.muted_sources(), {"微信": 1300.0})
        self.assertFalse(self.policy.is_muted("邮件"))

    def test_restore_mutes_emits_by_default(self) -> None:
        self.policy.mute_source("邮件", 5)
        self.policy.restore_mutes({"微信": self.clock.now + 300})

        self.assertEqual(self.mutes, [("邮件", True), ("邮件", False), ("微信", True)])

    def test_restore_mutes_can_skip_signals(self) -> None:
        self.policy.restore_mutes({"微信": self.clock.now + 300}, emit=False)

        self.assertTrue(self.policy.is_muted("微信"))
        self.assertEqual(self.mutes, [])

    def test_invalid_expiry_is_rejected(self) -> None:
        self.policy.mute_source_until("微信", float("nan"))
        self.assertFalse(self.policy.is_muted("微信"))


class BurstLimitTests(unittest.TestCase):
    def test_limits_can_be_changed_at_runtime(self) -> None:
        policy = make_policy(FakeClock())
        policy.set_burst_limits(2, 5.0, 30.0)

        self.assertEqual(policy.burst_threshold, 2)
        self.assertEqual(policy.burst_window_s, 5.0)
        self.assertEqual(policy.burst_cooldown_s, 30.0)
        self.assertEqual(policy.decide(make_item(1)), DECISION_SHOW)
        self.assertEqual(policy.decide(make_item(2)), DECISION_BURST)

    def test_limits_are_clamped(self) -> None:
        policy = make_policy(FakeClock())
        policy.set_burst_limits(1, 0.0, 0.0)

        self.assertEqual(policy.burst_threshold, 2)
        self.assertEqual(policy.burst_window_s, 0.1)
        self.assertEqual(policy.burst_cooldown_s, 0.1)


class MuteChoiceTests(unittest.TestCase):
    def test_choices(self) -> None:
        self.assertEqual(MUTE_CHOICES, ((5, "5分钟"), (30, "半小时"), (60, "一小时")))


if __name__ == "__main__":
    unittest.main()
