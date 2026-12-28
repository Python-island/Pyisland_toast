#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = [
#   "winrt-Windows.Foundation>=3,<4",
#   "winrt-Windows.Foundation.Collections>=3,<4",
#   "winrt-Windows.ApplicationModel>=3,<4",
#   "winrt-Windows.UI.Notifications>=3,<4",
#   "winrt-Windows.UI.Notifications.Management>=3,<4",
# ]
# ///
"""WinRT 通知读取能力诊断脚本。

用法：

    # 推荐：使用 uv 自动准备 Python 3.13 和依赖
    uv run --python 3.13 scripts/check_winrt_notifications.py

    # 只读取当前权限和通知数量，不弹出授权请求
    uv run --python 3.13 scripts/check_winrt_notifications.py --no-request

    # 持续监听新通知，每 2 秒轮询一次
    uv run --python 3.13 scripts/check_winrt_notifications.py --watch 2

    # 打印完整正文，不截断
    uv run --python 3.13 scripts/check_winrt_notifications.py --full

    # 打开 Windows 通知设置页
    uv run --python 3.13 scripts/check_winrt_notifications.py --open-settings

也可以在已安装依赖的 Python 3.13 环境中直接运行：

    python scripts/check_winrt_notifications.py
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import sys
from collections import Counter
from ctypes import wintypes
from datetime import datetime
from typing import Any


def configure_console() -> None:
    """尽量避免中文通知正文在 GBK 控制台上输出时编码失败。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def get_package_identity() -> str | None:
    """返回当前进程的 Windows 包全名；普通 Python/exe 无包身份时返回 None。"""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_current_package_full_name = kernel32.GetCurrentPackageFullName
        get_current_package_full_name.restype = ctypes.c_long
        get_current_package_full_name.argtypes = [
            ctypes.POINTER(wintypes.UINT),
            wintypes.LPWSTR,
        ]

        length = wintypes.UINT(0)
        result = get_current_package_full_name(ctypes.byref(length), None)

        # APPMODEL_ERROR_NO_PACKAGE = 15700
        if result == 15700:
            return None

        # ERROR_INSUFFICIENT_BUFFER = 122，此时 length 已被填充为所需字符数。
        if result not in (0, 122) or length.value == 0:
            return f"<读取包身份失败，Win32 错误码 {result}>"

        buffer = ctypes.create_unicode_buffer(length.value)
        result = get_current_package_full_name(ctypes.byref(length), buffer)
        if result != 0:
            return f"<读取包身份失败，Win32 错误码 {result}>"

        return buffer.value
    except Exception as exc:  # noqa: BLE001 - 诊断脚本需要展示所有异常
        return f"<包身份检查异常：{exc!r}>"


def enum_name(value: Any) -> str:
    return getattr(value, "name", str(value))


def format_time(value: Any) -> str:
    if isinstance(value, datetime):
        return value.astimezone().isoformat(timespec="seconds")
    return str(value)


def compact_text(text: str, full: bool, width: int = 160) -> str:
    normalized = " ".join((text or "").split())
    if full or len(normalized) <= width:
        return normalized
    return normalized[: width - 1] + "…"


def extract_texts(user_notification: Any) -> list[str]:
    """从 ToastGeneric 绑定中提取文本节点；不同通知模板可能没有该绑定。"""
    try:
        binding = user_notification.notification.visual.get_binding("ToastGeneric")
    except Exception as exc:  # noqa: BLE001
        return [f"<读取 ToastGeneric 绑定失败：{exc!r}>"]

    if binding is None:
        return []

    try:
        elements = binding.get_text_elements()
        return [str(getattr(element, "text", "") or "") for element in elements]
    except Exception as exc:  # noqa: BLE001
        return [f"<读取文本节点失败：{exc!r}>"]


def extract_app_info(notice: Any) -> tuple[str, str]:
    try:
        app_info = notice.app_info
        name = str(app_info.display_info.display_name or "<未知应用>")
        package_family_name = str(getattr(app_info, "package_family_name", "") or "")
        return name, package_family_name
    except Exception as exc:  # noqa: BLE001
        return f"<读取应用信息失败：{exc!r}>", ""


def notice_key(notice: Any) -> tuple[Any, str]:
    return notice.id, str(notice.creation_time)


def print_notification(index: int, notice: Any, full: bool) -> None:
    app_name, package_family_name = extract_app_info(notice)
    texts = extract_texts(notice)

    title = texts[0] if texts else "(未提取到标题)"
    body = "\n".join(texts[1:]) if len(texts) > 1 else ""

    print(f"\n[{index}] ID={notice.id}")
    print(f"    时间: {format_time(notice.creation_time)}")
    print(f"    应用: {app_name}")
    if package_family_name:
        print(f"    包族名: {package_family_name}")
    print(f"    文本节点数: {len(texts)}")
    print(f"    标题: {compact_text(title, full)}")
    if body:
        print(f"    正文: {compact_text(body, full)}")


async def get_toast_notifications(listener: Any) -> list[Any]:
    from winrt.windows.ui.notifications import NotificationKinds

    result = await listener.get_notifications_async(NotificationKinds.TOAST)
    return list(result)


def print_summary(notifications: list[Any], limit: int, full: bool) -> None:
    print(f"\n当前通知中心 Toast 数量：{len(notifications)}")

    app_counter: Counter[str] = Counter()
    text_node_counts: list[int] = []

    for notice in notifications:
        app_name, _ = extract_app_info(notice)
        app_counter[app_name] += 1
        text_node_counts.append(len(extract_texts(notice)))

    if app_counter:
        print("\n按应用统计（前 10 个）：")
        for name, count in app_counter.most_common(10):
            print(f"  {count:4d}  {name}")

    if text_node_counts:
        empty_text = sum(1 for count in text_node_counts if count == 0)
        print(f"\n其中 {empty_text} 条没有 ToastGeneric 文本节点，可能是自定义模板或非文本通知。")

    if limit > 0 and notifications:
        print(f"\n最近通知明细（最多 {limit} 条）：")
        # 通知列表顺序不保证一定按时间排序，这里只展示返回集合中的前 N 条。
        for index, notice in enumerate(notifications[:limit], start=1):
            print_notification(index, notice, full)
    elif limit == 0:
        print("\n已指定 --limit 0，不打印通知明细。")


async def request_and_get_listener(args: argparse.Namespace) -> tuple[Any, str] | None:
    from winrt.windows.ui.notifications.management import (
        UserNotificationListener,
        UserNotificationListenerAccessStatus,
    )

    listener = UserNotificationListener.current
    status = listener.get_access_status()

    print(f"当前访问状态：{enum_name(status)}")

    if status == UserNotificationListenerAccessStatus.DENIED:
        print("\n权限已被拒绝。RequestAccessAsync 通常不会再次弹窗。")
        print("请在 Windows“设置 → 系统 → 通知”中检查通知访问权限，或运行：")
        print("  uv run --python 3.13 scripts/check_winrt_notifications.py --open-settings")
        return listener, enum_name(status)

    if status != UserNotificationListenerAccessStatus.ALLOWED and not args.no_request:
        print("\n即将调用 RequestAccessAsync()。如果桌面出现系统授权弹窗，请点击“允许”。")
        status = await listener.request_access_async()
        print(f"授权请求返回状态：{enum_name(status)}")

    final_status = listener.get_access_status()
    if final_status != UserNotificationListenerAccessStatus.ALLOWED:
        print(f"\n当前未获得 Allowed 权限（{enum_name(final_status)}），因此不读取通知。")
        if args.no_request:
            print("可去掉 --no-request 重新运行以发起授权请求。")
        return listener, enum_name(final_status)

    return listener, enum_name(final_status)


async def run_once(args: argparse.Namespace) -> int:
    listener, _ = await request_and_get_listener(args)
    if listener is None:
        return 1

    notifications = await get_toast_notifications(listener)
    print_summary(notifications, args.limit, args.full)
    return 0


async def run_watch(args: argparse.Namespace) -> int:
    listener, _ = await request_and_get_listener(args)
    if listener is None:
        return 1

    interval = max(0.5, args.watch)
    print(f"\n开始轮询监听，间隔 {interval:.1f} 秒。按 Ctrl+C 退出。")
    print("首次快照只建立基线，不把已有通知当作新通知。")

    seen: set[tuple[Any, str]] = set()
    baseline = await get_toast_notifications(listener)
    for notice in baseline:
        seen.add(notice_key(notice))
    print(f"基线通知数量：{len(baseline)}")

    while True:
        await asyncio.sleep(interval)
        try:
            notifications = await get_toast_notifications(listener)
        except Exception as exc:  # noqa: BLE001
            print(f"[警告] 本轮读取失败：{exc!r}")
            continue

        for notice in notifications:
            key = notice_key(notice)
            if key in seen:
                continue
            seen.add(key)
            print("\n=== 发现新通知 ===")
            print_notification(0, notice, args.full)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="检查 WinRT UserNotificationListener 能读取到多少通知")
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="打印明细的最大条数，默认 20；设为 0 只看统计。",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="打印完整文本，不做截断。",
    )
    parser.add_argument(
        "--no-request",
        action="store_true",
        help="不主动弹出授权请求，只查询当前权限和数据。",
    )
    parser.add_argument(
        "--watch",
        type=float,
        default=0,
        metavar="SECONDS",
        help="持续轮询新通知；例如 --watch 2。",
    )
    parser.add_argument(
        "--open-settings",
        action="store_true",
        help="打开 Windows 通知设置页后退出。",
    )
    return parser.parse_args()


async def async_main(args: argparse.Namespace) -> int:
    print("=== Pyisland Toast / WinRT 通知读取诊断 ===")
    print(f"Python: {sys.version.split()[0]}")
    print(f"平台: {sys.platform}")
    print(f"Windows 包身份: {get_package_identity() or '无（普通 Python/exe 进程）'}")

    if args.open_settings:
        import os

        os.startfile("ms-settings:notifications")  # type: ignore[attr-defined]
        print("已尝试打开 Windows 通知设置页。")
        return 0

    try:
        import winrt.windows.ui.notifications.management  # noqa: F401
    except ImportError as exc:
        print("\n缺少 WinRT 依赖，请使用 uv run 自动安装，或手动安装：")
        print("  uv pip install --python .venv\\Scripts\\python.exe "
              "winrt-Windows.Foundation winrt-Windows.Foundation.Collections "
              "winrt-Windows.UI.Notifications winrt-Windows.UI.Notifications.Management")
        print(f"\n原始导入错误：{exc!r}")
        return 2

    if args.watch > 0:
        return await run_watch(args)
    return await run_once(args)


def main() -> int:
    configure_console()
    if sys.platform != "win32":
        print("该脚本只能在 Windows 上运行。")
        return 2

    args = parse_args()
    try:
        return asyncio.run(async_main(args))
    except KeyboardInterrupt:
        print("\n已退出。")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
