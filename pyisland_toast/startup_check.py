"""启动自检：发一条真实通知，再确认自己的通知源能把它读回来。

启动时用 win11toast 发送一条“Pytoast正在运行”，一举两得：

- 告诉用户程序已经在后台运行；
- 如果我们的通知源能在随后的快照里读回这条通知，说明
  “读取通知 → 弹到屏幕顶部”这条链路在当前机器上是通的。

无包身份的进程发出的通知读不到应用信息（``app_info`` 抛 E_NOTIMPL），
所以我们自己发的这条会显示成“未知应用”。这里按标题把它重新标成
``Pyisland Toast``，并尽量补上自己的图标。

日志里只记录自检码和通知 key，不记录其他通知的正文。
"""

from __future__ import annotations

import base64
import logging
import secrets
from collections.abc import Iterable
from dataclasses import replace

from PySide6.QtCore import QObject, QTimer, Signal

from .icons import icon_data_url
from .notifications.models import AppInfo, NotificationItem

logger = logging.getLogger(__name__)

STARTUP_TITLE = "Pytoast正在运行"
STARTUP_APP_NAME = "Pyisland Toast"
STARTUP_APP_ID = "pyisland.toast.startup"
STARTUP_GROUP = "pyisland-startup"
STARTUP_TAG = "pyisland-startup-running"

DEFAULT_TIMEOUT_MS = 15000
BODY_PREFIX = "如果你在屏幕顶部看到这条卡片，说明通知读取正常"

# 普通的 Python 进程没有包身份，"Python" 未注册时退到 PowerShell 的 AUMID。
POWERSHELL_APP_ID = "Microsoft.WindowsPowerShell_8wekyb3d8bbwe!Microsoft.WindowsPowerShell"

# 与 win11toast 默认模板结构一致，只把 launch 置空，避免点击通知时打开浏览器。
SAFE_XML = """
<toast activationType="protocol" launch="" scenario="{scenario}">
    <visual>
        <binding template='ToastGeneric'></binding>
    </visual>
</toast>
"""

STATE_IDLE = "idle"
STATE_PENDING = "pending"
STATE_PASSED = "passed"
STATE_FAILED = "failed"

_icon_cache: str | None = None
_icon_resolved = False


def build_body(token: str) -> str:
    """启动通知正文：带一个短自检码，方便确认读到的是本次启动发的。"""
    return f"{BODY_PREFIX}（自检码 {token}）。"


def new_token() -> str:
    """生成 4 位十六进制自检码。"""
    return secrets.token_hex(2).upper()


def is_startup_item(item: NotificationItem, token: str = "") -> bool:
    """判断是不是我们自己发的启动通知。

    传入 ``token`` 时要求正文里的自检码也匹配，用来确认是本次启动发的；
    不传 ``token`` 时只按标题匹配，用于给上一次运行留下的通知补标签。
    """
    if item.title != STARTUP_TITLE:
        return False
    if not token:
        return True
    return token in (item.body or "")


def app_icon_data_url() -> str | None:
    """返回应用图标的 Data URL；优先用真实图标文件，找不到时渲染托盘图标。"""
    global _icon_cache, _icon_resolved
    if _icon_resolved:
        return _icon_cache

    _icon_resolved = True
    _icon_cache = icon_data_url()
    if _icon_cache is not None:
        return _icon_cache

    try:
        from PySide6.QtCore import QBuffer, QIODevice

        from .tray import build_icon

        pixmap = build_icon(64).pixmap(64, 64)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        try:
            if not pixmap.save(buffer, "PNG"):
                return None
            data = bytes(buffer.data())
        finally:
            buffer.close()
        if not data:
            return None
        _icon_cache = "data:image/png;base64," + base64.b64encode(data).decode("ascii")
    except Exception:  # noqa: BLE001 - 图标只是锦上添花，失败不影响自检
        logger.debug("生成自检图标失败", exc_info=True)
        _icon_cache = None
    return _icon_cache


def relabel(item: NotificationItem) -> NotificationItem:
    """把启动通知的来源改成 Pyisland Toast，并重新生成去重键。"""
    app = AppInfo(
        app_id=STARTUP_APP_ID,
        name=STARTUP_APP_NAME,
        icon_data_url=app_icon_data_url(),
    )
    return replace(item, app=app, key="")


def send_startup_toast(token: str, *, app_id: str | None = None) -> str:
    """用 win11toast 发送启动通知，返回实际使用的 ``app_id``。

    发送前会先清掉同一分组里上一次运行留下的启动通知，避免每次启动
    都在通知中心里攒一条。所有候选 ``app_id`` 都失败时抛 ``RuntimeError``。
    """
    from win11toast import DEFAULT_APP_ID, clear_toast, notify

    candidates = (app_id,) if app_id else (DEFAULT_APP_ID, POWERSHELL_APP_ID)
    errors: list[str] = []

    for candidate in candidates:
        try:
            clear_toast(app_id=candidate, group=STARTUP_GROUP)
        except Exception:  # noqa: BLE001 - 清理失败不影响发送
            logger.debug("清理旧的启动通知失败：%s", candidate, exc_info=True)

        try:
            notify(
                title=STARTUP_TITLE,
                body=build_body(token),
                app_id=candidate,
                xml=SAFE_XML,
                group=STARTUP_GROUP,
                tag=STARTUP_TAG,
            )
        except Exception as exc:  # noqa: BLE001 - 逐个候选降级
            errors.append(f"{candidate}: {exc!r}")
            logger.warning("启动通知发送失败，尝试下一个 app_id：%s", candidate)
            continue
        return candidate

    raise RuntimeError("；".join(errors) or "没有可用的 app_id")


class StartupSelfCheck(QObject):
    """发送启动通知，并在随后的快照里确认能读回它。

    典型用法：把它作为 ``LiveController`` 的 ``snapshot_transform``，
    并在通知基线建立之后调用 ``start()``——基线之前发送的通知只会
    被当成历史通知，不会弹出来。
    """

    #: 启动通知已发送，参数为实际使用的 app_id。
    sent = Signal(str)
    #: 已在快照里读回本次启动通知，参数为通知 key。
    passed = Signal(str)
    #: 发送失败或超时未读回，参数为原因。
    failed = Signal(str)

    def __init__(
        self,
        *,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._timeout_ms = max(100, int(timeout_ms))
        self._state = STATE_IDLE
        self._token = ""
        self._app_id = ""
        self._detail = ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)

    # ---- 只读状态 ----

    @property
    def state(self) -> str:
        return self._state

    @property
    def token(self) -> str:
        return self._token

    @property
    def app_id(self) -> str:
        return self._app_id

    @property
    def detail(self) -> str:
        return self._detail

    @property
    def is_pending(self) -> bool:
        return self._state == STATE_PENDING

    # ---- 生命周期 ----

    def start(self, app_id: str | None = None) -> None:
        """发送启动通知并开始计时；只会在空闲状态下生效一次。"""
        if self._state != STATE_IDLE:
            return

        token = new_token()
        try:
            used = send_startup_toast(token, app_id=app_id)
        except Exception as exc:  # noqa: BLE001 - 自检失败不能影响主流程
            self._fail(f"发送启动通知失败：{exc}")
            return

        self._token = token
        self._app_id = used
        self._state = STATE_PENDING
        self._timer.start(self._timeout_ms)
        self.sent.emit(used)

    def cancel(self) -> None:
        """停止计时（应用退出时调用），不改变已得出的结论。"""
        self._timer.stop()

    # ---- 快照处理 ----

    def feed(self, snapshot: Iterable[NotificationItem]) -> list[NotificationItem]:
        """检查快照里有没有本次启动通知，并给自己的启动通知补上来源标签。

        返回值会交给 ``ToastManager``，所以这里必须返回完整快照。
        """
        items = list(snapshot)
        if not any(is_startup_item(item) for item in items):
            return items

        result: list[NotificationItem] = []
        for item in items:
            if not is_startup_item(item):
                result.append(item)
                continue

            relabeled = relabel(item)
            result.append(relabeled)

            if self._state == STATE_PENDING and is_startup_item(item, self._token):
                self._timer.stop()
                self._state = STATE_PASSED
                self._detail = relabeled.key
                self.passed.emit(relabeled.key)

        return result

    # ---- 内部 ----

    def _on_timeout(self) -> None:
        waited = f"{self._timeout_ms / 1000:g}"
        self._fail(f"{waited} 秒内没有读回启动通知")

    def _fail(self, reason: str) -> None:
        self._timer.stop()
        self._state = STATE_FAILED
        self._detail = reason
        logger.warning("启动自检失败：%s", reason)
        self.failed.emit(reason)
