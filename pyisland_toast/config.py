"""本地 JSON 配置：读取、校验和保存。

配置文件默认放在用户目录 ``%APPDATA%\\PyislandToast\\config.json``，
环境变量 ``PYISLAND_TOAST_CONFIG`` 可以覆盖路径（调试和测试用）。

字段口径：

- ``enabled``：总开关。关掉后不弹任何横幅，轮询和去重照常进行。
- ``displayScreen``：``cursor``（鼠标所在屏幕）或 ``primary``（主屏幕）。
- ``privacyMode``：隐私模式，卡片只显示“收到一条新通知”，不显示应用名、标题和正文。
- ``ignoreApps``：忽略的应用，按应用名匹配（也兼容 app_id），不区分大小写。
- ``doNotDisturb``：免打扰开关，重启后保留。
- ``burst``：同来源限流的阈值、时间窗和冷却秒数。
- ``mutedSources``：临时静默，``来源名 -> 到期时间（Unix 秒）``；已过期的会在读取时丢弃。

日志里只记录配置路径和开关状态，不记录通知正文。
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

CONFIG_DIR_NAME = "PyislandToast"
CONFIG_FILE_NAME = "config.json"
#: 覆盖配置文件路径的环境变量，调试和测试用。
CONFIG_PATH_ENV = "PYISLAND_TOAST_CONFIG"

SCREEN_MODES = ("cursor", "primary")

DEFAULT_BURST_THRESHOLD = 5
DEFAULT_BURST_WINDOW_S = 10.0
DEFAULT_BURST_COOLDOWN_S = 60.0

#: 阈值、时间窗和冷却的下限，和 ``NotifyPolicy`` 的钳制保持一致。
MIN_BURST_THRESHOLD = 2
MIN_BURST_SECONDS = 0.1


def config_path() -> Path:
    """返回配置文件路径：环境变量优先，否则 ``%APPDATA%\\PyislandToast\\config.json``。"""
    override = os.environ.get(CONFIG_PATH_ENV, "").strip()
    if override:
        return Path(override).expanduser()

    base = os.environ.get("APPDATA", "").strip()
    if base:
        return Path(base) / CONFIG_DIR_NAME / CONFIG_FILE_NAME

    try:
        return Path.home() / "AppData" / "Roaming" / CONFIG_DIR_NAME / CONFIG_FILE_NAME
    except RuntimeError:
        # 极端情况下拿不到用户目录：退回当前目录，保证配置仍可读写。
        logger.warning("无法确定用户目录，配置文件改放在当前目录")
        return Path.cwd() / CONFIG_FILE_NAME


@dataclass(slots=True)
class AppConfig:
    """一份校验过的配置；字段和 JSON 一一对应（``muted_sources`` 用 Unix 秒）。"""

    enabled: bool = True
    display_screen: str = "cursor"
    privacy_mode: bool = False
    ignore_apps: tuple[str, ...] = ()
    do_not_disturb: bool = False
    burst_threshold: int = DEFAULT_BURST_THRESHOLD
    burst_window_s: float = DEFAULT_BURST_WINDOW_S
    burst_cooldown_s: float = DEFAULT_BURST_COOLDOWN_S
    muted_sources: dict[str, float] = field(default_factory=dict)

    # ---- 构造 ----

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, now: float | None = None) -> AppConfig:
        """从 JSON 字典构造配置；类型不对的字段回退到默认值并记录警告。"""
        if not isinstance(data, dict):
            logger.warning("配置内容不是对象，使用默认配置")
            return cls()

        burst = data.get("burst")
        if not isinstance(burst, dict):
            burst = {}

        return cls(
            enabled=_as_bool(data.get("enabled"), True, "enabled"),
            display_screen=_as_screen(data.get("displayScreen")),
            privacy_mode=_as_bool(data.get("privacyMode"), False, "privacyMode"),
            ignore_apps=_as_str_tuple(data.get("ignoreApps"), "ignoreApps"),
            do_not_disturb=_as_bool(
                data.get("doNotDisturb"), False, "doNotDisturb"
            ),
            burst_threshold=_as_int(
                burst.get("threshold"),
                DEFAULT_BURST_THRESHOLD,
                "burst.threshold",
                minimum=MIN_BURST_THRESHOLD,
            ),
            burst_window_s=_as_float(
                burst.get("windowSeconds"),
                DEFAULT_BURST_WINDOW_S,
                "burst.windowSeconds",
                minimum=MIN_BURST_SECONDS,
            ),
            burst_cooldown_s=_as_float(
                burst.get("cooldownSeconds"),
                DEFAULT_BURST_COOLDOWN_S,
                "burst.cooldownSeconds",
                minimum=MIN_BURST_SECONDS,
            ),
            muted_sources=_as_mutes(data.get("mutedSources"), now=now),
        )

    def to_dict(self) -> dict[str, Any]:
        """转换成写回 JSON 的字典（字段名和读取时一致）。"""
        return {
            "enabled": self.enabled,
            "displayScreen": self.display_screen,
            "privacyMode": self.privacy_mode,
            "ignoreApps": list(self.ignore_apps),
            "doNotDisturb": self.do_not_disturb,
            "burst": {
                "threshold": self.burst_threshold,
                "windowSeconds": self.burst_window_s,
                "cooldownSeconds": self.burst_cooldown_s,
            },
            "mutedSources": {
                key: round(float(until), 3) for key, until in self.muted_sources.items()
            },
        }

    # ---- 便捷方法 ----

    def active_mutes(self, now: float | None = None) -> dict[str, float]:
        """返回还没到期的静默；``now`` 缺省用当前时间。"""
        moment = time.time() if now is None else float(now)
        return {
            key: until
            for key, until in self.muted_sources.items()
            if float(until) > moment
        }


def load_config(path: Path | str | None = None, *, now: float | None = None) -> AppConfig:
    """读取配置文件；文件不存在或内容非法时返回默认配置。"""
    target = Path(path) if path is not None else config_path()

    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        logger.info("配置文件不存在，使用默认配置：%s", target)
        return AppConfig()
    except OSError as exc:
        logger.warning("配置文件读取失败，使用默认配置：%s（%s）", target, exc)
        return AppConfig()

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning("配置文件不是合法 JSON，使用默认配置：%s（%s）", target, exc)
        return AppConfig()

    return AppConfig.from_dict(data, now=now)


def save_config(config: AppConfig, path: Path | str | None = None) -> Path:
    """把配置写回文件（先写临时文件再替换，避免写一半损坏）。"""
    target = Path(path) if path is not None else config_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    payload = json.dumps(config.to_dict(), ensure_ascii=False, indent=2)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(payload + "\n", encoding="utf-8")
    temporary.replace(target)
    return target


def ensure_config_file(path: Path | str | None = None) -> tuple[AppConfig, Path, bool]:
    """读取配置；文件不存在时写入一份默认配置。

    返回 ``(配置, 路径, 是否新建)``。
    """
    target = Path(path) if path is not None else config_path()
    created = not target.exists()
    config = load_config(target)
    if created:
        try:
            save_config(config, target)
        except OSError as exc:  # 只读目录等情况下不阻塞启动
            logger.warning("默认配置写入失败：%s（%s）", target, exc)
    return config, target, created


def describe(config: AppConfig) -> str:
    """返回一行不含通知内容的配置摘要，用于启动日志。"""
    return (
        f"启用={'开' if config.enabled else '关'} "
        f"屏幕={config.display_screen} "
        f"隐私={'开' if config.privacy_mode else '关'} "
        f"忽略={len(config.ignore_apps)} "
        f"免打扰={'开' if config.do_not_disturb else '关'} "
        f"限流={config.burst_threshold}条/{config.burst_window_s:g}秒 "
        f"冷却={config.burst_cooldown_s:g}秒 "
        f"静默={len(config.active_mutes())}"
    )


# ---- 字段校验 ----


def _as_bool(value: Any, default: bool, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    logger.warning("配置 %s 不是布尔值，使用默认值 %s", name, default)
    return default


def _as_screen(value: Any) -> str:
    if isinstance(value, str) and value.strip().lower() in SCREEN_MODES:
        return value.strip().lower()
    if value is not None:
        logger.warning("配置 displayScreen 无效，使用默认值 cursor")
    return "cursor"


def _as_str_tuple(value: Any, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        logger.warning("配置 %s 不是数组，已忽略", name)
        return ()

    names: list[str] = []
    for entry in value:
        if not isinstance(entry, str):
            logger.warning("配置 %s 里有非字符串项，已忽略", name)
            continue
        text = entry.strip()
        if text and text not in names:
            names.append(text)
    return tuple(names)


def _as_int(value: Any, default: int, name: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        if value is not None:
            logger.warning("配置 %s 不是数字，使用默认值 %s", name, default)
        return default
    return max(minimum, int(value))


def _as_float(value: Any, default: float, name: str, *, minimum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        if value is not None:
            logger.warning("配置 %s 不是数字，使用默认值 %s", name, default)
        return default
    return max(minimum, float(value))


def _as_mutes(value: Any, *, now: float | None) -> dict[str, float]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        logger.warning("配置 mutedSources 不是对象，已忽略")
        return {}

    moment = time.time() if now is None else float(now)
    mutes: dict[str, float] = {}
    for key, until in value.items():
        if not isinstance(key, str) or not key.strip():
            logger.warning("配置 mutedSources 里有无效来源名，已忽略")
            continue
        if isinstance(until, bool) or not isinstance(until, (int, float)):
            logger.warning("配置 mutedSources[%s] 不是数字，已忽略", key)
            continue
        if float(until) <= moment:
            continue  # 已过期的静默直接丢弃
        mutes[key.strip()] = float(until)
    return mutes
