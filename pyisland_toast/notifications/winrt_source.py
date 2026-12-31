"""WinRT UserNotificationListener 通知源。

WinRT 命名空间包全部在方法内部延迟导入：没有安装 winrt 依赖时本模块
仍然可以导入，解析函数也能用假对象做单元测试。

日志里只记录应用标识和数量，不记录通知标题与正文。
"""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .models import (
    FALLBACK_TITLE,
    UNKNOWN_APP_NAME,
    AppInfo,
    NotificationItem,
    estimate_duration_ms,
)
from .source import ACCESS_ALLOWED, ACCESS_DENIED, NotificationAccessError

logger = logging.getLogger(__name__)

TOAST_BINDING = "ToastGeneric"
DEFAULT_LOGO_SIZE = 32
MAX_ICON_BYTES = 512 * 1024
MAX_ICON_ATTEMPTS = 3


def enum_name(value: Any) -> str:
    """把 WinRT 枚举转换成稳定的状态字符串。"""
    name = getattr(value, "name", None)
    return str(name) if name else str(value)


@dataclass(frozen=True, slots=True)
class AppIdentity:
    """通知来源应用标识。

    ``display_info`` 保留原始 WinRT 对象，仅用于读取图标，
    不会传给 QWebChannel。
    """

    app_id: str
    name: str
    display_info: Any = None


def _first_text(*getters: Any) -> str:
    """依次尝试多个属性，返回第一个非空字符串。"""
    for getter in getters:
        try:
            text = str(getter() or "").strip()
        except Exception:  # noqa: BLE001 - 逐个降级，不让单个属性中断
            logger.debug("读取应用属性失败", exc_info=True)
            continue
        if text:
            return text
    return ""


def extract_app(notice: Any) -> AppIdentity:
    """读取通知来源应用信息。

    个别系统应用读取 ``display_info.display_name`` 会抛
    ``OSError(22, '尚未实现')``，这里逐级降级，不抛异常。
    """
    try:
        app_info = notice.app_info
    except Exception:  # noqa: BLE001
        logger.debug("读取 app_info 失败", exc_info=True)
        return AppIdentity(app_id="", name=UNKNOWN_APP_NAME)

    app_id = _first_text(
        lambda: app_info.app_user_model_id,
        lambda: app_info.package_family_name,
    )

    display_info = None
    try:
        display_info = app_info.display_info
    except Exception:  # noqa: BLE001
        logger.debug("读取 display_info 失败", exc_info=True)

    name = ""
    if display_info is not None:
        try:
            name = str(display_info.display_name or "").strip()
        except Exception:  # noqa: BLE001
            logger.debug("读取 display_name 失败", exc_info=True)

    return AppIdentity(
        app_id=app_id,
        name=name or app_id or UNKNOWN_APP_NAME,
        display_info=display_info,
    )


def extract_texts(notice: Any) -> list[str]:
    """从 ``ToastGeneric`` 绑定里提取文本节点。

    没有该绑定（自定义模板或非文本通知）时返回空列表；
    读取失败时抛出异常，由调用方按单条通知隔离。
    """
    visual = notice.notification.visual
    binding = visual.get_binding(TOAST_BINDING)
    if binding is None:
        return []

    texts: list[str] = []
    for element in binding.get_text_elements():
        text = str(getattr(element, "text", "") or "").strip()
        if text:
            texts.append(text)
    return texts


def _to_iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def parse_notification(
    notice: Any,
    *,
    identity: AppIdentity | None = None,
    icon_data_url: str | None = None,
) -> NotificationItem:
    """把一条 WinRT ``UserNotification`` 解析成内部模型。

    第一个文本节点作为标题，其余节点用换行拼接为正文；
    没有文本节点时降级为“收到一条新通知”。
    """
    identity = identity or extract_app(notice)
    texts = extract_texts(notice)

    title = texts[0] if texts else FALLBACK_TITLE
    body = "\n".join(texts[1:]) if len(texts) > 1 else ""
    native_id = int(notice.id)

    app = AppInfo(
        app_id=identity.app_id or f"unknown:{native_id}",
        name=identity.name or UNKNOWN_APP_NAME,
        icon_data_url=icon_data_url,
    )

    return NotificationItem(
        native_id=native_id,
        creation_time=_to_iso(notice.creation_time),
        app=app,
        title=title,
        body=body,
        duration_ms=estimate_duration_ms(title, body),
    )


def _close_quietly(resource: Any) -> None:
    try:
        resource.close()
    except Exception:  # noqa: BLE001 - 关闭失败不影响主流程
        pass


async def read_logo_data_url(
    display_info: Any,
    size: int = DEFAULT_LOGO_SIZE,
) -> str | None:
    """把应用图标流读成 Data URL；读不到或体积过大时返回 ``None``。"""
    import winrt.windows.foundation as foundation
    import winrt.windows.storage.streams as streams

    reference = display_info.get_logo(foundation.Size(size, size))
    if reference is None:
        return None

    stream = await reference.open_read_async()
    try:
        total = int(getattr(stream, "size", 0) or 0)
        if total <= 0 or total > MAX_ICON_BYTES:
            return None

        content_type = str(getattr(stream, "content_type", "") or "")
        reader = streams.DataReader(stream)
        try:
            loaded = int(await reader.load_async(total))
            buffer = bytearray(loaded)
            if loaded:
                # PyWinRT 4.x 的 read_bytes 原地填充传入的 bytearray。
                reader.read_bytes(buffer)
        finally:
            _close_quietly(reader)
    finally:
        _close_quietly(stream)

    if not buffer:
        return None

    mime = content_type if content_type.startswith("image/") else "image/png"
    encoded = base64.b64encode(bytes(buffer)).decode("ascii")
    return f"data:{mime};base64,{encoded}"


class WinRTNotificationSource:
    """读取 Windows 通知中心里的 Toast 通知。

    默认只读取；只有显式调用 ``remove_notification`` 时才删除系统通知，
    “隐藏横幅”和“删除系统通知”保持为两个独立动作。
    """

    def __init__(
        self,
        *,
        include_icons: bool = True,
        logo_size: int = DEFAULT_LOGO_SIZE,
    ) -> None:
        self._include_icons = include_icons
        self._logo_size = max(16, int(logo_size))
        self._listener: Any = None
        self._icon_cache: dict[str, str] = {}
        self._icon_attempts: dict[str, int] = {}
        self.skipped_count = 0

    # ---- 权限 ----

    def _get_listener(self) -> Any:
        if self._listener is None:
            from winrt.windows.ui.notifications.management import (
                UserNotificationListener,
            )

            self._listener = UserNotificationListener.current
        return self._listener

    async def get_access_status(self) -> str:
        """只查询权限，不弹授权框。"""
        return enum_name(self._get_listener().get_access_status())

    async def request_access(self) -> str:
        """必要时申请权限，返回最终状态。

        已经是 ``ALLOWED`` 或 ``DENIED`` 时不再调用 ``RequestAccessAsync``：
        被拒绝后系统通常不会再次弹窗，只会白白阻塞。
        """
        listener = self._get_listener()
        status = enum_name(listener.get_access_status())
        if status in (ACCESS_ALLOWED, ACCESS_DENIED):
            return status
        return enum_name(await listener.request_access_async())

    # ---- 快照 ----

    async def fetch_snapshot(self) -> list[NotificationItem]:
        """读取当前通知中心里的全部 Toast 通知。

        权限缺失时抛 ``NotificationAccessError``，不会返回空列表。
        """
        status = await self.get_access_status()
        if status != ACCESS_ALLOWED:
            raise NotificationAccessError(status)

        from winrt.windows.ui.notifications import NotificationKinds

        result = await self._get_listener().get_notifications_async(
            NotificationKinds.TOAST
        )

        items: list[NotificationItem] = []
        for notice in result:
            try:
                identity = extract_app(notice)
                icon = await self._icon_for(identity)
                items.append(
                    parse_notification(
                        notice,
                        identity=identity,
                        icon_data_url=icon,
                    )
                )
            except Exception:  # noqa: BLE001 - 单条失败不能影响整轮快照
                self.skipped_count += 1
                logger.debug("解析单条通知失败，已跳过", exc_info=True)

        return items

    # ---- 删除 ----

    async def remove_notification(self, native_id: int) -> bool:
        """从通知中心删除一条通知；成功返回 ``True``。

        ``UserNotificationListener.remove_notification`` 是同步调用，
        通知已经不在或没有权限时返回 ``False``，不会抛给调用方。
        """
        status = await self.get_access_status()
        if status != ACCESS_ALLOWED:
            logger.warning("没有通知读取权限（%s），无法删除通知", status)
            return False

        try:
            self._get_listener().remove_notification(int(native_id))
        except Exception:  # noqa: BLE001 - 删除失败不影响主流程
            logger.debug("删除系统通知失败：native_id=%s", native_id, exc_info=True)
            return False
        return True

    async def _icon_for(self, identity: AppIdentity) -> str | None:
        """按 app_id 缓存图标 Data URL；失败最多重试若干次。"""
        if not self._include_icons or not identity.app_id:
            return None
        if identity.display_info is None:
            return None

        cached = self._icon_cache.get(identity.app_id)
        if cached is not None:
            return cached

        attempts = self._icon_attempts.get(identity.app_id, 0)
        if attempts >= MAX_ICON_ATTEMPTS:
            return None
        self._icon_attempts[identity.app_id] = attempts + 1

        try:
            data_url = await read_logo_data_url(identity.display_info, self._logo_size)
        except Exception:  # noqa: BLE001
            logger.debug("读取应用图标失败：%s", identity.app_id, exc_info=True)
            return None

        if data_url is not None:
            self._icon_cache[identity.app_id] = data_url
        return data_url
