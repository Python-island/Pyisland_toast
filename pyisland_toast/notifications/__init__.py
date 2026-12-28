"""通知采集模块：模型、去重、通知源与轮询线程。"""

from .dedupe import NotificationTracker, SnapshotDiff, diff_snapshots
from .fake_source import FakeNotificationSource
from .models import AppInfo, NotificationItem, estimate_duration_ms, make_key
from .poller import NotificationPollThread
from .source import (
    ACCESS_ALLOWED,
    ACCESS_DENIED,
    ACCESS_UNSPECIFIED,
    NotificationAccessError,
    NotificationSource,
)
from .winrt_source import WinRTNotificationSource

__all__ = [
    "ACCESS_ALLOWED",
    "ACCESS_DENIED",
    "ACCESS_UNSPECIFIED",
    "AppInfo",
    "FakeNotificationSource",
    "NotificationAccessError",
    "NotificationItem",
    "NotificationPollThread",
    "NotificationSource",
    "NotificationTracker",
    "SnapshotDiff",
    "WinRTNotificationSource",
    "diff_snapshots",
    "estimate_duration_ms",
    "make_key",
]
