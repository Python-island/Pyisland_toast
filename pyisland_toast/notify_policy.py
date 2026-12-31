"""通知策略：总开关、免打扰、忽略应用、按来源限流和临时静默。

- **总开关**：``enabled=False`` 时所有新通知都不弹横幅，轮询和去重照常进行。
- **免打扰**：开启后所有新通知都不弹横幅，轮询和去重照常进行。
- **忽略应用**：命中忽略列表的通知直接不弹，也不计入限流次数。
- **限流**：同一来源在短时间内的通知数量达到阈值时直接打断，并发出
  ``burstDetected``，由窗口管理器弹出“是否要设为短时间不弹出”的告示。
- **临时静默**：用户选择 5 分钟 / 半小时 / 一小时后，该来源在到期前不再弹横幅；
  静默到期时刻用 ``mute_clock``（默认墙上时间），这样可以写进配置文件跨重启保留。

日志里只记录来源名称和数量，不记录通知正文。
"""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

from .notifications.models import NotificationItem

logger = logging.getLogger(__name__)

DECISION_SHOW = "show"
DECISION_QUIET = "quiet"
DECISION_MUTED = "muted"
DECISION_BURST = "burst"
DECISION_IGNORED = "ignored"

DEFAULT_BURST_THRESHOLD = 5
DEFAULT_BURST_WINDOW_S = 10.0
# 打断后如果用户没有选择静默时长，冷却这段时间再恢复展示。
DEFAULT_BURST_COOLDOWN_S = 60.0

#: 告示上的按钮：``(分钟数, 按钮文案)``。
MUTE_CHOICES: tuple[tuple[int, str], ...] = (
    (5, "5分钟"),
    (30, "半小时"),
    (60, "一小时"),
)


def source_key(item: NotificationItem) -> str:
    """限流和静默按“来源”分组。

    无包身份进程发出的通知读不到应用信息，``app_id`` 会退化成
    ``unknown:<通知 ID>``（每条都不一样），所以优先按应用名分组。
    """
    return item.app.name or item.app.app_id or "unknown"


def normalize_app_name(value: str) -> str:
    """把应用名或 app_id 规范化成忽略列表里用的比较形式。"""
    return str(value).strip().casefold()


@dataclass(slots=True)
class _SourceState:
    times: deque[float] = field(default_factory=deque)
    latched_until: float = 0.0
    name: str = ""


class NotifyPolicy(QObject):
    """决定一条通知要不要弹横幅。"""

    #: 免打扰开关变化。
    doNotDisturbChanged = Signal(bool)
    #: 总开关变化。
    enabledChanged = Signal(bool)
    #: 某个来源触发限流，参数为 (来源标识, 显示名, 窗口内次数)。
    burstDetected = Signal(str, str, int)
    #: 某个来源的静默状态变化，参数为 (来源标识, 是否静默)。
    muteChanged = Signal(str, bool)

    def __init__(
        self,
        *,
        burst_threshold: int = DEFAULT_BURST_THRESHOLD,
        burst_window_s: float = DEFAULT_BURST_WINDOW_S,
        burst_cooldown_s: float = DEFAULT_BURST_COOLDOWN_S,
        clock: Callable[[], float] = time.monotonic,
        mute_clock: Callable[[], float] = time.time,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._threshold = max(2, int(burst_threshold))
        self._window = max(0.1, float(burst_window_s))
        self._cooldown = max(0.1, float(burst_cooldown_s))
        self._clock = clock
        self._mute_clock = mute_clock
        self._enabled = True
        self._dnd = False
        self._ignored: frozenset[str] = frozenset()
        self._ignored_names: tuple[str, ...] = ()
        self._states: dict[str, _SourceState] = {}
        self._mutes: dict[str, float] = {}

    # ---- 只读状态 ----

    @property
    def do_not_disturb(self) -> bool:
        return self._dnd

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def ignored_apps(self) -> tuple[str, ...]:
        """当前忽略列表（按配置里的原样大小写保存，比较时不区分大小写）。"""
        return self._ignored_names

    @property
    def burst_threshold(self) -> int:
        return self._threshold

    @property
    def burst_window_s(self) -> float:
        return self._window

    @property
    def burst_cooldown_s(self) -> float:
        return self._cooldown

    def is_muted(self, key: str) -> bool:
        """来源当前是否处于临时静默（过期会自动解除）。"""
        return self._purge_expired(key) is not None

    def muted_remaining(self, key: str) -> float:
        """来源还要静默多少秒；未静默时返回 0。"""
        expiry = self._purge_expired(key)
        return max(0.0, expiry - self._mute_clock()) if expiry is not None else 0.0

    def muted_sources(self) -> dict[str, float]:
        """返回还没到期的静默：``来源 -> 到期时刻``，用于写进配置文件。"""
        for key in list(self._mutes):
            self._purge_expired(key)
        return dict(self._mutes)

    # ---- 开关、忽略列表与限流参数 ----

    def set_enabled(self, enabled: bool) -> None:
        """总开关；关闭后不弹任何横幅。"""
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        logger.info("通知岛已%s", "启用" if enabled else "停用")
        self.enabledChanged.emit(enabled)

    def set_do_not_disturb(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._dnd:
            return
        self._dnd = enabled
        logger.info("免打扰已%s", "开启" if enabled else "关闭")
        self.doNotDisturbChanged.emit(enabled)

    def set_ignored_apps(self, names: Iterable[str]) -> None:
        """设置忽略列表；按应用名匹配，也兼容 app_id，不区分大小写。"""
        cleaned: list[str] = []
        for name in names:
            text = str(name).strip()
            if text and text not in cleaned:
                cleaned.append(text)

        normalized = frozenset(normalize_app_name(name) for name in cleaned)
        if normalized == self._ignored:
            return
        self._ignored = normalized
        self._ignored_names = tuple(cleaned)
        logger.info("忽略应用列表已更新，共 %d 个", len(normalized))

    def set_burst_limits(
        self,
        threshold: int,
        window_s: float,
        cooldown_s: float,
    ) -> None:
        """运行时修改限流参数（重新加载配置时使用）；已有计数保留。"""
        self._threshold = max(2, int(threshold))
        self._window = max(0.1, float(window_s))
        self._cooldown = max(0.1, float(cooldown_s))
        logger.info(
            "限流参数已更新：%d 条 / %.0f 秒，冷却 %.0f 秒",
            self._threshold,
            self._window,
            self._cooldown,
        )

    # ---- 静默 ----

    def mute_source(self, key: str, minutes: int) -> float:
        """把来源静默若干分钟，返回到期时刻（``mute_clock()`` 的时间基准）。"""
        minutes = max(1, int(minutes))
        return self.mute_source_until(key, self._mute_clock() + minutes * 60)

    def mute_source_until(self, key: str, expiry: float) -> float:
        """把来源静默到指定时刻（``mute_clock()`` 的时间基准，Unix 秒）。"""
        expiry = float(expiry)
        if not math.isfinite(expiry):
            logger.warning("静默到期时刻无效：%s", key)
            return self._mute_clock()

        state = self._states.get(key)
        if state is not None:
            state.times.clear()
            state.latched_until = 0.0

        self._mutes[key] = expiry
        logger.info("来源 %s 已静默，到期时刻 %.0f", key, expiry)
        self.muteChanged.emit(key, True)
        return expiry

    def unmute_source(self, key: str) -> None:
        if self._mutes.pop(key, None) is not None:
            logger.info("来源 %s 的静默已解除", key)
            self.muteChanged.emit(key, False)

    def restore_mutes(self, mutes: Mapping[str, float], *, emit: bool = True) -> None:
        """用配置文件里的静默列表整体替换当前静默；已过期的会被丢弃。

        ``emit=False`` 时不发 ``muteChanged``（启动时使用，避免重复写回配置）。
        """
        for key in list(self._mutes):
            del self._mutes[key]
            if emit:
                self.muteChanged.emit(key, False)

        now = self._mute_clock()
        for key, expiry in mutes.items():
            name = str(key).strip()
            if not name:
                continue
            try:
                until = float(expiry)
            except (TypeError, ValueError):
                logger.warning("静默到期时刻无效：%s", name)
                continue
            if until <= now:
                continue
            self._mutes[name] = until
            if emit:
                self.muteChanged.emit(name, True)

    def reset(self) -> None:
        """清空计数和静默，重新开始监听时调用。"""
        self._states.clear()
        for key in list(self._mutes):
            del self._mutes[key]
            self.muteChanged.emit(key, False)

    # ---- 决策 ----

    def decide(self, item: NotificationItem, *, count: bool = True) -> str:
        """返回 ``DECISION_*`` 之一。

        ``count=False`` 用于“已有通知的内容更新”：同样受总开关、免打扰、忽略、
        静默和限流约束，但不计入限流次数，避免进度类通知的频繁更新被误判成刷屏。
        """
        key = source_key(item)
        now = self._clock()

        if not self._enabled:
            return DECISION_QUIET

        if self._dnd:
            return DECISION_QUIET

        if self._is_ignored(item):
            return DECISION_IGNORED

        if self._purge_expired(key) is not None:
            return DECISION_MUTED

        state = self._states.setdefault(key, _SourceState())
        if not state.name:
            state.name = item.app.name or key

        if state.latched_until and now >= state.latched_until:
            state.times.clear()
            state.latched_until = 0.0
        if state.latched_until:
            return DECISION_BURST

        if not count:
            return DECISION_SHOW

        state.times.append(now)
        while state.times and now - state.times[0] > self._window:
            state.times.popleft()

        if len(state.times) >= self._threshold:
            hits = len(state.times)
            state.latched_until = now + self._cooldown
            logger.info("来源 %s 在 %.0f 秒内出现 %d 条通知，已打断", key, self._window, hits)
            self.burstDetected.emit(key, state.name or key, hits)
            return DECISION_BURST

        return DECISION_SHOW

    # ---- 内部 ----

    def _is_ignored(self, item: NotificationItem) -> bool:
        if not self._ignored:
            return False

        for value in (item.app.name, item.app.app_id):
            if not value:
                continue
            if normalize_app_name(value) in self._ignored:
                return True
        return False

    def _purge_expired(self, key: str) -> float | None:
        """返回未过期的静默到期时刻；已过期则清除并返回 ``None``。"""
        expiry = self._mutes.get(key)
        if expiry is None:
            return None
        if expiry > self._mute_clock():
            return expiry
        del self._mutes[key]
        self.muteChanged.emit(key, False)
        return None
