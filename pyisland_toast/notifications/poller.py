"""通知轮询线程：独立 ``QThread`` + 线程内 asyncio 事件循环。

WinRT 的异步 API 不能直接在 Qt 主线程里等待，这里把整个轮询循环放进
独立线程，再通过 Qt Signal 把快照发回 UI 线程。

第一次快照只用于建立基线，是否弹出由 ``ToastManager`` 决定。
"""

from __future__ import annotations

import asyncio
import logging

from PySide6.QtCore import QThread, Signal

from .models import NotificationItem
from .source import ACCESS_ALLOWED, NotificationSource

logger = logging.getLogger(__name__)

DEFAULT_INTERVAL = 2.0
MIN_INTERVAL = 0.5


class NotificationPollThread(QThread):
    """按固定间隔拉取通知快照的线程。"""

    snapshotReady = Signal(object)  # list[NotificationItem]
    accessChanged = Signal(str)  # ALLOWED / DENIED / UNSPECIFIED
    failed = Signal(str)  # 面向用户的状态说明，不包含通知正文
    #: 删除系统通知的结果，参数为 (native_id, 是否成功)。
    removeFinished = Signal(int, bool)
    stopped = Signal()

    def __init__(
        self,
        source: NotificationSource,
        *,
        interval: float = DEFAULT_INTERVAL,
        request_access: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._source = source
        self._interval = max(MIN_INTERVAL, float(interval))
        self._request_access = request_access
        self._stop_requested = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wakeup: asyncio.Event | None = None

    @property
    def interval(self) -> float:
        return self._interval

    def request_stop(self) -> None:
        """请求线程尽快退出；线程安全，可从 UI 线程调用。"""
        self._stop_requested = True
        loop = self._loop
        wakeup = self._wakeup
        if loop is None or wakeup is None:
            return
        try:
            loop.call_soon_threadsafe(wakeup.set)
        except RuntimeError:
            # 事件循环已经关闭，线程会自然结束。
            pass

    def request_remove(self, native_id: int) -> None:
        """请求删除通知中心里的一条通知；线程安全，可从 UI 线程调用。

        结果通过 ``removeFinished`` 发回；线程没在跑时直接报告失败。
        """
        target = int(native_id)
        loop = self._loop
        if loop is None or loop.is_closed():
            self.removeFinished.emit(target, False)
            return

        coro = self._remove(target)
        try:
            asyncio.run_coroutine_threadsafe(coro, loop)
        except RuntimeError:
            # 事件循环已经关闭，线程会自然结束。
            coro.close()
            self.removeFinished.emit(target, False)

    # ---- QThread ----

    def run(self) -> None:  # noqa: D102 - Qt 入口
        try:
            asyncio.run(self._main())
        except Exception as exc:  # noqa: BLE001 - 线程不能把异常抛给 Qt
            logger.debug("轮询线程异常退出", exc_info=True)
            self.failed.emit(f"通知轮询线程异常退出：{exc!r}")
        finally:
            self.stopped.emit()

    # ---- 线程内协程 ----

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wakeup = asyncio.Event()
        if self._stop_requested:
            self._wakeup.set()

        status = await self._resolve_access()
        self.accessChanged.emit(status)
        if status != ACCESS_ALLOWED:
            self.failed.emit(f"未获得通知读取权限（{status}），轮询已停止。")
            return

        try:
            snapshot = await self._source.fetch_snapshot()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"读取通知快照失败：{exc!r}")
            return
        self.snapshotReady.emit(snapshot)

        while not self._stop_requested:
            await self._sleep_or_wake()
            if self._stop_requested:
                break

            status = await self._source.get_access_status()
            if status != ACCESS_ALLOWED:
                self.accessChanged.emit(status)
                self.failed.emit(f"通知读取权限已变为 {status}，轮询已停止。")
                return

            try:
                snapshot = await self._source.fetch_snapshot()
            except Exception as exc:  # noqa: BLE001 - 单轮失败不终止轮询
                self.failed.emit(f"读取通知快照失败：{exc!r}")
                continue
            self.snapshotReady.emit(snapshot)

    async def _resolve_access(self) -> str:
        if self._request_access:
            return await self._source.request_access()
        return await self._source.get_access_status()

    async def _sleep_or_wake(self) -> None:
        """等待一个轮询间隔；被 ``request_stop`` 唤醒时立即返回。"""
        wakeup = self._wakeup
        if wakeup is None:
            await asyncio.sleep(self._interval)
            return
        try:
            await asyncio.wait_for(wakeup.wait(), timeout=self._interval)
        except asyncio.TimeoutError:
            return
        wakeup.clear()

    async def _remove(self, native_id: int) -> None:
        """在线程内的事件循环里删除一条系统通知，并把结果发回 UI 线程。"""
        remove = getattr(self._source, "remove_notification", None)
        ok = False
        if callable(remove):
            try:
                ok = bool(await remove(native_id))
            except Exception:  # noqa: BLE001 - 删除失败不影响轮询
                logger.debug("删除系统通知失败：native_id=%s", native_id, exc_info=True)
        self.removeFinished.emit(native_id, ok)
