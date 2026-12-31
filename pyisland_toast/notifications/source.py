"""通知源接口与权限状态常量。

真实的 WinRT 源和测试用的假源都实现同一套异步接口，
这样 ``NotificationPollThread`` 不需要知道数据来自哪里。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import NotificationItem

ACCESS_ALLOWED = "ALLOWED"
ACCESS_DENIED = "DENIED"
ACCESS_UNSPECIFIED = "UNSPECIFIED"


class NotificationAccessError(RuntimeError):
    """当前没有通知读取权限。

    权限缺失必须显式报错，不能把空列表当成“没有通知”。
    """

    def __init__(self, status: str) -> None:
        super().__init__(f"通知读取权限状态：{status}")
        self.status = status


@runtime_checkable
class NotificationSource(Protocol):
    """通知源协议。"""

    async def get_access_status(self) -> str:
        """只查询权限，不弹授权框。"""

    async def request_access(self) -> str:
        """必要时申请权限，返回最终状态。"""

    async def fetch_snapshot(self) -> list[NotificationItem]:
        """读取当前通知中心里的全部 Toast 通知。"""

    async def remove_notification(self, native_id: int) -> bool:
        """从通知中心删除一条通知，成功返回 ``True``。

        这是“删除系统通知”，和隐藏我们自己的横幅是两件事；
        删除失败（没有权限、通知已经不在）时返回 ``False``，不抛异常。
        """
