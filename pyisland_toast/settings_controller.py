"""设置窗口的业务逻辑：改动立即生效，关闭窗口时一次性写盘。

口径：设置窗口里改一项就立刻作用到策略和窗口管理器，但打开期间不写配置文件——
应用改动期间 :attr:`SettingsController.deferring` 为真，策略信号触发的自动保存会被跳过；
窗口关闭时调用 :meth:`SettingsController.flush` 把最终状态写回 ``config.json``。
托盘开关和告示按钮触发的保存不受影响。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Signal

from .config import SCREEN_MODES, AppConfig

if TYPE_CHECKING:  # 只用于类型标注，运行时不需要导入 Qt 窗口相关模块
    from .notify_policy import NotifyPolicy
    from .windows.toast_manager import ToastManager

logger = logging.getLogger(__name__)

SETTING_ENABLED = "enabled"
SETTING_DO_NOT_DISTURB = "do_not_disturb"
SETTING_PRIVACY_MODE = "privacy_mode"
SETTING_DISPLAY_SCREEN = "display_screen"

#: 第一版设置窗口支持的项。
SETTINGS: tuple[str, ...] = (
    SETTING_ENABLED,
    SETTING_DO_NOT_DISTURB,
    SETTING_PRIVACY_MODE,
    SETTING_DISPLAY_SCREEN,
)


class SettingsController(QObject):
    """把设置窗口的改动应用到运行中的策略和窗口管理器，并负责延后写盘。"""

    #: 有改动还没写盘，参数为是否未写盘。
    dirtyChanged = Signal(bool)

    def __init__(
        self,
        *,
        config_provider: Callable[[], AppConfig],
        policy: NotifyPolicy,
        manager: ToastManager,
        screen_state: dict[str, str],
        persist: Callable[[], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._config_provider = config_provider
        self._policy = policy
        self._manager = manager
        self._screen_state = screen_state
        self._persist = persist
        self._deferring = False
        self._dirty = False

    # ---- 只读状态 ----

    @property
    def deferring(self) -> bool:
        """是否正在应用设置改动；为真时调用方应跳过自动写盘。"""
        return self._deferring

    @property
    def dirty(self) -> bool:
        """有改动还没写回配置文件。"""
        return self._dirty

    # ---- 配置下发 ----

    def config_json(self) -> str:
        """当前配置的 JSON 字符串，字段名和 ``config.json`` 一致。"""
        return json.dumps(self._config_provider().to_dict(), ensure_ascii=False)

    # ---- 改动 ----

    def apply(self, name: str, value: Any) -> None:
        """应用一项改动：立刻作用到策略和窗口管理器，不写盘。"""
        if name not in SETTINGS:
            logger.warning("未知的设置项：%s", name)
            return

        config = self._config_provider()
        self._deferring = True
        try:
            if name == SETTING_ENABLED:
                config.enabled = bool(value)
                self._policy.set_enabled(bool(value))
            elif name == SETTING_DO_NOT_DISTURB:
                self._policy.set_do_not_disturb(bool(value))
                config.do_not_disturb = bool(self._policy.do_not_disturb)
            elif name == SETTING_PRIVACY_MODE:
                config.privacy_mode = bool(value)
                self._manager.set_privacy_mode(bool(value))
            else:  # SETTING_DISPLAY_SCREEN
                mode = str(value).strip().lower()
                if mode not in SCREEN_MODES:
                    logger.warning("无效的屏幕来源：%s", value)
                    return
                config.display_screen = mode
                self._screen_state["mode"] = mode
                self._manager.set_screen_mode(mode)
        finally:
            self._deferring = False

        self._mark_dirty()

    def flush(self) -> None:
        """把还没写盘的改动一次性写回配置文件；没有改动时什么都不做。"""
        if not self._dirty:
            return
        self._dirty = False
        self.dirtyChanged.emit(False)
        self._persist()

    # ---- 内部 ----

    def _mark_dirty(self) -> None:
        if self._dirty:
            return
        self._dirty = True
        self.dirtyChanged.emit(True)
