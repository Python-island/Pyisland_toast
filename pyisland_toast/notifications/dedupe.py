"""快照差异与去重。

纯函数实现：输入是上一次快照和本次快照，输出新增、更新和删除。
首次快照只建立基线，不产生任何新增事件，避免启动时把通知中心里的
历史消息全部弹出来。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .models import NotificationItem


@dataclass(frozen=True, slots=True)
class SnapshotDiff:
    """一次快照与上一次快照之间的差异。"""

    added: tuple[NotificationItem, ...] = ()
    updated: tuple[NotificationItem, ...] = ()
    removed: tuple[str, ...] = ()
    baseline: bool = False

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.updated or self.removed)


def _display_order(item: NotificationItem) -> tuple[str, int]:
    """按创建时间、再按通知 ID 排序，保证多条通知的展示顺序稳定。"""
    return (item.creation_time, item.native_id)


def diff_snapshots(
    previous: Mapping[str, NotificationItem],
    current: Iterable[NotificationItem],
) -> SnapshotDiff:
    """比较两次快照。

    - ``added``：本次新出现的 key。
    - ``updated``：key 已存在但内容指纹发生变化。
    - ``removed``：上一次存在、本次消失的 key。

    同一个 key 在单次快照里重复出现时只保留最后一条，避免重复弹窗。
    """
    current_map: dict[str, NotificationItem] = {}
    for item in current:
        current_map[item.key] = item

    added = [item for key, item in current_map.items() if key not in previous]
    updated = [
        item
        for key, item in current_map.items()
        if key in previous and previous[key].fingerprint != item.fingerprint
    ]
    removed = [key for key in previous if key not in current_map]

    added.sort(key=_display_order)
    updated.sort(key=_display_order)

    return SnapshotDiff(
        added=tuple(added),
        updated=tuple(updated),
        removed=tuple(removed),
    )


class NotificationTracker:
    """维护上一次快照，把连续快照转换成差异事件。

    只保留“当前快照”而不保留“历史见过的所有 key”，
    因此通知被删除后即使以相同 key 再次出现，也会被正确识别为新增。
    """

    def __init__(self) -> None:
        self._previous: dict[str, NotificationItem] = {}
        self._baseline_ready = False

    @property
    def baseline_ready(self) -> bool:
        return self._baseline_ready

    @property
    def known_count(self) -> int:
        return len(self._previous)

    def apply(self, snapshot: Iterable[NotificationItem]) -> SnapshotDiff:
        """应用一次快照并返回差异；第一次调用只建立基线。"""
        items = list(snapshot)

        if not self._baseline_ready:
            self._previous = {item.key: item for item in items}
            self._baseline_ready = True
            return SnapshotDiff(baseline=True)

        diff = diff_snapshots(self._previous, items)
        self._previous = {item.key: item for item in items}
        return diff

    def reset(self) -> None:
        """清空基线，下一次快照会重新只建立基线。"""
        self._previous.clear()
        self._baseline_ready = False
