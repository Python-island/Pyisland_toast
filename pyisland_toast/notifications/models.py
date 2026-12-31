"""通知数据模型与桥接 payload。

这里只放纯数据结构和纯函数，不依赖 Qt 或 WinRT，
因此可以在没有图形环境、没有通知权限的情况下直接做单元测试。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

DEFAULT_DURATION_MS = 5000
MIN_DURATION_MS = 4000
MAX_DURATION_MS = 9000

FALLBACK_TITLE = "收到一条新通知"
UNKNOWN_APP_NAME = "未知应用"

CLOSE_ACTION_ID = "close"
CLOSE_ACTION_LABEL = "关闭"

#: 卡片上“删除系统通知”按钮的动作 id：隐藏横幅并从通知中心删除该条通知。
REMOVE_ACTION_ID = "remove"


def make_key(app_id: str, native_id: int, creation_time: str) -> str:
    """生成稳定去重键：``app_id + native_id + creation_time``。

    只用通知 ID 会在应用复用 ID、或通知被删除后重新出现时产生误判，
    因此把创建时间一起纳入。
    """
    return f"{app_id}|{native_id}|{creation_time}"


def estimate_duration_ms(title: str, body: str = "") -> int:
    """按文本长度估算横幅停留时间。

    基础 4 秒，超过 20 个字后每个字增加 50ms，上限 9 秒。
    """
    length = len(title or "") + len(body or "")
    extra = max(0, length - 20) * 50
    return max(MIN_DURATION_MS, min(MAX_DURATION_MS, MIN_DURATION_MS + extra))


@dataclass(frozen=True, slots=True)
class AppInfo:
    """通知来源应用。"""

    app_id: str
    name: str
    icon_data_url: str | None = None


@dataclass(frozen=True, slots=True)
class NotificationItem:
    """一条已经解析好的系统通知。

    ``key`` 留空时会根据 ``app.app_id + native_id + creation_time`` 自动生成；
    显式传入时以外部传入的为准，方便测试构造固定 key。
    """

    native_id: int
    creation_time: str
    app: AppInfo
    title: str
    body: str = ""
    summary: str = ""
    duration_ms: int = DEFAULT_DURATION_MS
    sticky: bool = False
    key: str = ""
    #: 卡片上的额外按钮，``(动作 id, 按钮文案)``；为空时前端只显示关闭按钮。
    actions: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not self.key:
            object.__setattr__(
                self,
                "key",
                make_key(self.app.app_id, self.native_id, self.creation_time),
            )

    @property
    def fingerprint(self) -> tuple[str, str, str, str, bool]:
        """内容指纹：同一 key 下用于判断通知内容是否发生更新。

        故意不包含图标和停留时间，避免图标加载完成时被误判成内容更新。
        """
        return (self.app.app_id, self.title, self.body, self.summary, self.sticky)

    @property
    def timestamp(self) -> str:
        """本地时间 ``HH:MM``；``creation_time`` 无法解析时返回空字符串。"""
        try:
            moment = datetime.fromisoformat(self.creation_time)
        except (TypeError, ValueError):
            return ""
        if moment.tzinfo is not None:
            moment = moment.astimezone()
        return moment.strftime("%H:%M")

    def to_payload(self) -> dict[str, object]:
        """转换成发给 Vue 的桥接 JSON 数据。

        只包含普通 JSON 类型，不把 WinRT 对象泄漏给 QWebChannel。
        """
        actions = [
            {"id": action_id, "label": label} for action_id, label in self.actions
        ] or [{"id": CLOSE_ACTION_ID, "label": CLOSE_ACTION_LABEL}]

        return {
            "id": self.key,
            "appName": self.app.name or UNKNOWN_APP_NAME,
            "title": self.title or FALLBACK_TITLE,
            "body": self.body,
            "icon": self.app.icon_data_url or "",
            "timestamp": self.timestamp,
            "duration": self.duration_ms,
            "sticky": self.sticky,
            "actions": actions,
            #: 只有真实通知（native_id >= 0）才允许从通知中心删除；告示是本地生成的。
            "canRemove": self.native_id >= 0,
        }
