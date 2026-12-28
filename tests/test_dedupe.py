"""快照去重逻辑的单元测试：基线、新增、重复快照、删除后重建。"""

from __future__ import annotations

import unittest

from pyisland_toast.notifications.dedupe import (
    NotificationTracker,
    diff_snapshots,
)
from pyisland_toast.notifications.models import AppInfo, NotificationItem

APP = AppInfo(app_id="app", name="测试应用")


def item(
    native_id: int,
    creation_time: str = "2026-12-28T06:30:00+00:00",
    **overrides,
) -> NotificationItem:
    data = {
        "native_id": native_id,
        "creation_time": creation_time,
        "app": APP,
        "title": f"标题 {native_id}",
        "body": f"正文 {native_id}",
    }
    data.update(overrides)
    return NotificationItem(**data)


class DiffSnapshotsTests(unittest.TestCase):
    def test_empty_previous_reports_everything_as_added(self) -> None:
        diff = diff_snapshots({}, [item(1), item(2)])
        self.assertEqual([i.native_id for i in diff.added], [1, 2])
        self.assertEqual(diff.removed, ())
        self.assertEqual(diff.updated, ())
        self.assertFalse(diff.baseline)
        self.assertTrue(diff.has_changes)

    def test_identical_snapshot_reports_no_changes(self) -> None:
        first = item(1)
        diff = diff_snapshots({first.key: first}, [item(1)])
        self.assertFalse(diff.has_changes)

    def test_new_key_is_added(self) -> None:
        first = item(1)
        diff = diff_snapshots({first.key: first}, [item(1), item(2)])
        self.assertEqual([i.native_id for i in diff.added], [2])
        self.assertEqual(diff.removed, ())

    def test_missing_key_is_removed(self) -> None:
        first, second = item(1), item(2)
        diff = diff_snapshots(
            {first.key: first, second.key: second},
            [item(1)],
        )
        self.assertEqual(diff.removed, (second.key,))
        self.assertEqual(diff.added, ())

    def test_changed_content_is_updated_not_added(self) -> None:
        first = item(1)
        changed = item(1, body="更新后的正文")
        diff = diff_snapshots({first.key: first}, [changed])

        self.assertEqual(diff.added, ())
        self.assertEqual([i.native_id for i in diff.updated], [1])
        self.assertEqual(diff.updated[0].body, "更新后的正文")

    def test_icon_change_alone_is_not_an_update(self) -> None:
        first = item(1)
        with_icon = item(1, app=AppInfo(app_id="app", name="测试应用", icon_data_url="data:x"))
        diff = diff_snapshots({first.key: first}, [with_icon])
        self.assertFalse(diff.has_changes)

    def test_duplicate_keys_in_one_snapshot_are_collapsed(self) -> None:
        diff = diff_snapshots({}, [item(1), item(1)])
        self.assertEqual(len(diff.added), 1)

    def test_added_items_are_ordered_by_creation_time(self) -> None:
        late = item(1, creation_time="2026-12-28T07:00:00+00:00")
        early = item(2, creation_time="2026-12-28T06:00:00+00:00")
        diff = diff_snapshots({}, [late, early])
        self.assertEqual([i.native_id for i in diff.added], [2, 1])


class NotificationTrackerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tracker = NotificationTracker()

    def test_first_snapshot_only_builds_baseline(self) -> None:
        diff = self.tracker.apply([item(1), item(2)])

        self.assertTrue(diff.baseline)
        self.assertEqual(diff.added, ())
        self.assertEqual(diff.updated, ())
        self.assertEqual(diff.removed, ())
        self.assertFalse(diff.has_changes)
        self.assertTrue(self.tracker.baseline_ready)
        self.assertEqual(self.tracker.known_count, 2)

    def test_second_snapshot_reports_new_notification(self) -> None:
        self.tracker.apply([item(1)])
        diff = self.tracker.apply([item(1), item(2)])

        self.assertFalse(diff.baseline)
        self.assertEqual([i.native_id for i in diff.added], [2])

    def test_repeated_snapshot_reports_nothing(self) -> None:
        self.tracker.apply([item(1)])
        self.assertFalse(self.tracker.apply([item(1)]).has_changes)
        self.assertFalse(self.tracker.apply([item(1)]).has_changes)

    def test_notification_removed_then_recreated_is_added_again(self) -> None:
        self.tracker.apply([item(1)])

        removed = self.tracker.apply([])
        self.assertEqual(removed.removed, (item(1).key,))

        recreated = self.tracker.apply([item(1)])
        self.assertEqual([i.native_id for i in recreated.added], [1])

    def test_same_id_with_new_creation_time_is_a_new_notification(self) -> None:
        self.tracker.apply([item(1)])
        diff = self.tracker.apply([item(1, creation_time="2026-12-28T08:00:00+00:00")])
        self.assertEqual(len(diff.added), 1)
        self.assertEqual(diff.updated, ())

    def test_update_after_baseline(self) -> None:
        self.tracker.apply([item(1)])
        diff = self.tracker.apply([item(1, title="新标题")])
        self.assertEqual(diff.added, ())
        self.assertEqual([i.title for i in diff.updated], ["新标题"])

    def test_reset_makes_next_snapshot_a_baseline_again(self) -> None:
        self.tracker.apply([item(1)])
        self.tracker.reset()

        self.assertFalse(self.tracker.baseline_ready)
        diff = self.tracker.apply([item(1), item(2)])
        self.assertTrue(diff.baseline)
        self.assertEqual(diff.added, ())


if __name__ == "__main__":
    unittest.main()
