"""测试与演示用的假通知源。

实现与 ``WinRTNotificationSource`` 相同的异步接口，
用于在不读取真实系统通知的情况下验证去重、队列和堆叠。
"""

from __future__ import annotations

import threading
from collections.abc import Iterable

from .models import NotificationItem
from .source import ACCESS_ALLOWED, NotificationAccessError


class FakeNotificationSource:
    """内存里的通知集合，线程安全，可从任意线程 push/remove。"""

    def __init__(
        self,
        items: Iterable[NotificationItem] | None = None,
        *,
        status: str = ACCESS_ALLOWED,
    ) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, NotificationItem] = {}
        self._status = status
        for item in items or ():
            self._items[item.key] = item

    # ---- 通知源接口 ----

    async def get_access_status(self) -> str:
        with self._lock:
            return self._status

    async def request_access(self) -> str:
        return await self.get_access_status()

    async def fetch_snapshot(self) -> list[NotificationItem]:
        with self._lock:
            if self._status != ACCESS_ALLOWED:
                raise NotificationAccessError(self._status)
            return list(self._items.values())

    async def remove_notification(self, native_id: int) -> bool:
        """按 ``native_id`` 删除一条通知；找不到时返回 ``False``。"""
        with self._lock:
            for key, item in list(self._items.items()):
                if item.native_id == int(native_id):
                    del self._items[key]
                    return True
        return False

    # ---- 测试/演示辅助 ----

    def set_status(self, status: str) -> None:
        with self._lock:
            self._status = status

    def push(self, item: NotificationItem) -> None:
        with self._lock:
            self._items[item.key] = item

    def remove(self, key: str) -> None:
        with self._lock:
            self._items.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)
