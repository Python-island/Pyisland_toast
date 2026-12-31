"""监听控制器：管理轮询线程生命周期，并把快照交给 ``ToastManager``。

托盘和命令行都通过它来暂停、恢复和停止监听。恢复时会重建基线，
避免把暂停期间堆积的通知一次性全部弹出来。
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Iterable

from PySide6.QtCore import QObject, Signal

from .notifications.models import NotificationItem
from .notifications.poller import NotificationPollThread
from .notifications.source import ACCESS_ALLOWED, NotificationSource
from .windows.toast_manager import ToastManager

logger = logging.getLogger(__name__)

STATE_STARTING = "starting"
STATE_LISTENING = "listening"
STATE_PAUSED = "paused"
STATE_DENIED = "denied"
STATE_ERROR = "error"
STATE_STOPPED = "stopped"

# 轮询线程被请求停止后，等待它退出的最长时间。
STOP_WAIT_MS = 2000
FINAL_STOP_WAIT_MS = 3000


class _AccessProbe(QObject):
    """后台线程查询权限后，用信号把结果送回 UI 线程。"""

    finished = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.finished.connect(self.deleteLater)


class LiveController(QObject):
    """把通知源、轮询线程和窗口管理器串起来。"""

    #: 状态变化，参数为 (state, detail)。
    statusChanged = Signal(str, str)
    #: 手动检查权限的结果。
    accessChecked = Signal(str)
    #: 已经过 ``snapshot_transform`` 处理、即将交给窗口管理器的快照。
    snapshotReceived = Signal(object)
    #: 删除系统通知的结果，参数为 (native_id, 是否成功)。
    removeFinished = Signal(int, bool)

    def __init__(
        self,
        source: NotificationSource,
        manager: ToastManager,
        *,
        interval: float = 2.0,
        request_access: bool = True,
        snapshot_transform: Callable[[list[NotificationItem]], list[NotificationItem]]
        | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = source
        self._manager = manager
        self._interval = interval
        self._request_access = request_access
        self._snapshot_transform = snapshot_transform
        self._poller: NotificationPollThread | None = None
        self._state = STATE_STOPPED
        self._detail = ""

    # ---- 只读状态 ----

    @property
    def state(self) -> str:
        return self._state

    @property
    def detail(self) -> str:
        return self._detail

    @property
    def is_running(self) -> bool:
        poller = self._poller
        return poller is not None and poller.isRunning()

    # ---- 生命周期 ----

    def start(self) -> None:
        """启动轮询；已经在运行时什么都不做。"""
        if self.is_running:
            return

        self._stop_poller(STOP_WAIT_MS)

        poller = NotificationPollThread(
            self._source,
            interval=self._interval,
            request_access=self._request_access,
            parent=self,
        )
        poller.snapshotReady.connect(self._on_snapshot)
        poller.accessChanged.connect(self._on_access_changed)
        poller.failed.connect(self._on_failed)
        poller.removeFinished.connect(self.removeFinished)

        self._poller = poller
        self._set_state(STATE_STARTING)
        poller.start()

    def pause(self) -> None:
        """暂停监听；已经停止时只更新状态。"""
        if self.is_running:
            self._stop_poller(STOP_WAIT_MS)
        self._set_state(STATE_PAUSED)

    def resume(self) -> None:
        """恢复监听，并重建基线。"""
        self._manager.reset_baseline()
        self.start()

    def stop(self) -> None:
        """停止监听并等待线程退出，应用退出前调用。"""
        self._stop_poller(FINAL_STOP_WAIT_MS)
        self._set_state(STATE_STOPPED)

    def request_remove(self, native_id: int) -> None:
        """请求删除通知中心里的一条通知；结果通过 ``removeFinished`` 发回。"""
        poller = self._poller
        if poller is None:
            self.removeFinished.emit(int(native_id), False)
            return
        poller.request_remove(native_id)

    def check_access_async(self) -> None:
        """在后台线程查询权限，结果通过 ``accessChecked`` 发回 UI 线程。"""
        probe = _AccessProbe(self)
        probe.finished.connect(self.accessChecked)
        source = self._source

        def worker() -> None:
            try:
                status = asyncio.run(source.get_access_status())
            except Exception as exc:  # noqa: BLE001 - 查询失败也要给出可见结果
                status = f"ERROR: {exc!r}"
            probe.finished.emit(status)

        threading.Thread(target=worker, daemon=True).start()

    # ---- 内部 ----

    def _on_snapshot(self, snapshot: Iterable[NotificationItem]) -> None:
        """把快照交给转换函数（启动自检用），再交给窗口管理器。"""
        items = list(snapshot)
        transform = self._snapshot_transform
        if transform is not None:
            try:
                items = list(transform(items))
            except Exception:  # noqa: BLE001 - 转换失败不能影响正常展示
                logger.warning("快照转换失败，改用原始快照", exc_info=True)
                items = list(snapshot)

        self.snapshotReceived.emit(items)
        self._manager.handle_snapshot(items)

    def _stop_poller(self, wait_ms: int) -> None:
        poller = self._poller
        if poller is None:
            return
        self._poller = None

        if poller.isRunning():
            poller.request_stop()
            if not poller.wait(wait_ms):
                logger.warning("轮询线程未在 %dms 内退出", wait_ms)

        try:
            poller.snapshotReady.disconnect(self._on_snapshot)
        except Exception:  # noqa: BLE001 - 可能已经断开
            pass

    def _set_state(self, state: str, detail: str = "") -> None:
        if state == self._state and detail == self._detail:
            return
        self._state = state
        self._detail = detail
        self.statusChanged.emit(state, detail)

    def _on_access_changed(self, status: str) -> None:
        if status == ACCESS_ALLOWED:
            self._set_state(STATE_LISTENING)
        else:
            self._set_state(STATE_DENIED, status)

    def _on_failed(self, message: str) -> None:
        if self._state == STATE_DENIED:
            # 权限状态已经表达了原因，不再覆盖成错误态。
            return
        logger.warning("通知轮询失败：%s", message)
        self._set_state(STATE_ERROR, message)
