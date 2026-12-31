"""Pyisland Toast 启动入口。

M2 阶段支持三种通知来源：

- ``winrt``：读取 Windows 通知中心的真实 Toast（默认）。
- ``fake``：内存假源，用于在没有真实通知时验证展示与替换。
- ``demo``：M1 的单条示例通知。

屏幕顶部只有一个通知窗口：新通知到达时直接顶掉旧通知，不会往下堆叠。
触发同来源刷屏拦截时，告示单独弹在屏幕右上角，不占用通知窗口，也就不会丢弃通知。

M3 起 live 模式默认带系统托盘，可以暂停/继续监听、检查权限、打开通知设置、重新加载配置和退出。

M3-3 起读取本地 JSON 配置（``%APPDATA%\\PyislandToast\\config.json``）：
屏幕来源、隐私模式、忽略应用、总开关，以及免打扰、限流参数和临时静默都会持久化；
托盘里的“重新加载配置”会重新读文件并立即应用。

M3-4 起卡片右侧有两个按钮：``×`` 只隐藏横幅，``🗑`` 隐藏横幅并请求把这条通知
从通知中心删除；删除结果只打印 ``[remove] native_id=…``，不记录标题和正文。

M3-6 起托盘里有“设置…”：设置窗口（QWebEngine + Vue）可以改总开关、免打扰、
隐私模式和显示屏幕。改动立即生效，关闭窗口时才一次性写回配置文件；
``--settings`` 可以在启动后直接打开设置窗口。

真实源（``winrt``）启动后会在通知基线建立时发一条“Pytoast正在运行”，
并确认自己的通知源能读回它（启动自检）；``--no-startup-toast`` 可关闭。
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from .config import AppConfig, describe, ensure_config_file, load_config, save_config
from .controller import LiveController
from .notifications.fake_source import FakeNotificationSource
from .notifications.models import AppInfo, NotificationItem
from .notifications.winrt_source import WinRTNotificationSource
from .notify_policy import NotifyPolicy
from .settings_controller import (
    SETTING_DISPLAY_SCREEN,
    SETTING_DO_NOT_DISTURB,
    SETTING_ENABLED,
    SETTING_PRIVACY_MODE,
    SettingsController,
)
from .startup_check import StartupSelfCheck
from .tray import TrayController
from .windows.settings_window import SettingsWindow
from .windows.toast_manager import ToastManager
from .windows.toast_window import ANCHOR_TOP_RIGHT, ToastWindow
from .windows.webengine_profile import destroy_object, release_profile

DEMO_PAYLOAD = {
    "appName": "Pyisland Toast",
    "title": "M1 Vue 通知卡片已接入",
    "body": "窗口宽度会根据标题和正文自动收缩或换行，点击右上角按钮可播放离场动画。",
}

FAKE_SAMPLES = (
    ("Pyisland Toast", "单窗口展示", "新通知到达时会直接顶掉这条，旧通知立刻消失。"),
    ("微信", "张三", "晚上一起吃饭吗？"),
    ("邮件", "周报提醒", "本周周报还没有提交，请尽快完成。"),
    (
        "系统",
        "存储空间不足",
        "系统盘剩余空间不足 10%，建议清理临时文件或迁移大文件到其他磁盘。",
    ),
    ("下载", "任务完成", "pyisland_toast.zip"),
)
FAKE_DURATION_MS = 4000
FAKE_FIRST_DELAY_MS = 1200
FAKE_INTERVAL_MS = 1500


def configure_console() -> None:
    """尽量避免中文输出在 GBK 控制台上编码失败。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - 控制台编码只是增强
            pass


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Pyisland Toast")
    parser.add_argument(
        "--source",
        choices=("winrt", "fake", "demo"),
        default="winrt",
        help="通知来源：winrt 读取系统通知，fake 使用内存假源，demo 显示单条示例。",
    )
    parser.add_argument(
        "--screen",
        choices=("cursor", "primary"),
        default=None,
        help=(
            "通知显示在鼠标所在屏幕还是主屏幕；"
            "不传时取配置文件 displayScreen，未配置时跟随鼠标。"
        ),
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=12.0,
        help="demo 模式示例通知自动关闭时间，单位秒，默认 12 秒。",
    )
    parser.add_argument(
        "--dev",
        action="store_true",
        help="加载 Vite 开发服务器 http://127.0.0.1:5173。",
    )
    parser.add_argument(
        "--debug-bounds",
        action="store_true",
        help="在页面边缘显示调试边框，用于观察实际窗口尺寸。",
    )
    parser.add_argument(
        "--settings",
        action="store_true",
        help="启动后直接打开设置窗口（调试用）。",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=2.0,
        help="winrt/fake 模式的轮询间隔，单位秒，默认 2 秒。",
    )
    parser.add_argument(
        "--no-request-access",
        action="store_true",
        help="只查询通知权限，不主动弹出系统授权框。",
    )
    parser.add_argument(
        "--no-tray",
        action="store_true",
        help="不显示系统托盘图标（检查模式默认就不显示）。",
    )
    parser.add_argument(
        "--no-startup-toast",
        action="store_true",
        help="启动时不发送“Pytoast正在运行”自检通知（仅对 winrt 源生效）。",
    )
    parser.add_argument(
        "--fake-count",
        type=int,
        default=5,
        help="fake 模式依次推送的通知条数，默认 5。",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="自动化检查模式：打印关键事件后自动退出。",
    )
    parser.add_argument(
        "--check-seconds",
        type=float,
        default=6.0,
        help="检查模式运行多少秒后退出，默认 6 秒。",
    )
    return parser.parse_args(argv)


def build_fake_item(index: int) -> NotificationItem:
    app_name, title, body = FAKE_SAMPLES[index % len(FAKE_SAMPLES)]
    return NotificationItem(
        native_id=1000 + index,
        creation_time=datetime.now().astimezone().isoformat(timespec="seconds"),
        app=AppInfo(app_id=f"fake.{index % len(FAKE_SAMPLES)}", name=app_name),
        title=title,
        body=body,
        duration_ms=FAKE_DURATION_MS,
    )


def schedule_fake_notifications(source: FakeNotificationSource, count: int) -> None:
    """演示用：每隔一小段时间往假源里塞一条通知。"""

    def push_next(index: int) -> None:
        if index >= count:
            return
        source.push(build_fake_item(index))
        QTimer.singleShot(FAKE_INTERVAL_MS, lambda: push_next(index + 1))

    QTimer.singleShot(FAKE_FIRST_DELAY_MS, lambda: push_next(0))


def run_demo(app: QApplication, args: argparse.Namespace) -> int:
    """M1 行为：单个窗口展示一条内置示例通知。"""
    app.setQuitOnLastWindowClosed(True)

    window = ToastWindow(
        screen_mode=args.screen,
        dev=args.dev,
        debug_bounds=args.debug_bounds,
    )

    if args.check:
        window.bridge.sizeChanged.connect(
            lambda width, height: print(f"reported_size={width:.1f}x{height:.1f}")
        )

    window.present(
        DEMO_PAYLOAD,
        duration_ms=max(1500, int(args.duration * 1000)),
    )

    screen = window.current_screen()
    if screen is not None:
        area = screen.availableGeometry()
        geometry = window.geometry()
        print(
            "screen="
            f"{screen.name()} "
            f"available=({area.x()},{area.y()},{area.width()}x{area.height()}) "
            f"window=({geometry.x()},{geometry.y()},"
            f"{geometry.width()}x{geometry.height()})"
        )

    if args.check:
        QTimer.singleShot(int(args.check_seconds * 1000), app.quit)

    try:
        return app.exec()
    finally:
        # 先销毁窗口（连带 page），再由 main 释放共享 profile。
        destroy_object(window)


def print_status(state: str, detail: str = "") -> None:
    """把控制器状态打印到控制台。"""
    text = f"[notify] 状态：{state}"
    if detail:
        text += f"（{detail}）"
    print(text)


def open_notification_settings() -> None:
    """打开 Windows 通知设置页。"""
    if sys.platform != "win32":
        return
    try:
        os.startfile("ms-settings:notifications")  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001 - 打开设置失败不应影响主流程
        print(f"[warn] 打开通知设置失败：{exc!r}", file=sys.stderr)


def apply_config(
    config: AppConfig,
    *,
    policy: NotifyPolicy,
    manager: ToastManager,
    screen_state: dict[str, str],
) -> None:
    """把配置应用到策略和窗口管理器；启动和托盘“重新加载配置”共用这一段。"""
    policy.set_enabled(config.enabled)
    policy.set_do_not_disturb(config.do_not_disturb)
    policy.set_ignored_apps(config.ignore_apps)
    policy.set_burst_limits(
        config.burst_threshold,
        config.burst_window_s,
        config.burst_cooldown_s,
    )
    policy.restore_mutes(config.muted_sources, emit=False)
    manager.set_privacy_mode(config.privacy_mode)
    screen_state["mode"] = config.display_screen
    manager.set_screen_mode(config.display_screen)


def sync_config_from_policy(config: AppConfig, policy: NotifyPolicy) -> None:
    """把运行时的免打扰和临时静默回填到配置对象（写盘前调用）。"""
    config.do_not_disturb = policy.do_not_disturb
    config.muted_sources = policy.muted_sources()


def run_live(
    app: QApplication,
    args: argparse.Namespace,
    config: AppConfig,
    config_file,
) -> int:
    """M2/M3 行为：轮询通知源，由 ToastManager 在单个窗口里展示最新通知。"""
    # 通知窗口关闭不代表应用退出，否则最后一条横幅消失时进程就结束了。
    app.setQuitOnLastWindowClosed(False)

    # 屏幕策略可能被“重新加载配置”改掉，窗口工厂每次创建时都读最新值。
    screen_state = {"mode": args.screen or config.display_screen}

    def create_window() -> ToastWindow:
        return ToastWindow(
            screen_mode=screen_state["mode"],
            dev=args.dev,
            debug_bounds=args.debug_bounds,
        )

    def create_prompt_window() -> ToastWindow:
        """限流告示用右上角窗口：不挡顶部中间的通知，也就不用丢弃通知。"""
        return ToastWindow(
            screen_mode=screen_state["mode"],
            dev=args.dev,
            debug_bounds=args.debug_bounds,
            anchor=ANCHOR_TOP_RIGHT,
        )

    policy = NotifyPolicy(parent=app)
    manager = ToastManager(
        create_window,
        screen_mode=screen_state["mode"],
        policy=policy,
        prompt_window_factory=create_prompt_window,
    )
    apply_config(config, policy=policy, manager=manager, screen_state=screen_state)

    # 免打扰和临时静默要写回配置文件；应用配置期间不重复写。
    applying = {"busy": False}

    # 设置窗口打开期间可能连续改好几项：改动立即生效，但写盘推迟到窗口关闭。
    settings_holder: dict[str, SettingsController] = {}

    def persist() -> None:
        controller = settings_holder.get("controller")
        if applying["busy"] or (controller is not None and controller.deferring):
            return
        sync_config_from_policy(config, policy)
        try:
            save_config(config, config_file)
        except OSError as exc:  # 只读目录等情况下不影响主流程
            print(f"[warn] 配置保存失败：{exc!r}", file=sys.stderr)

    def reload_config() -> None:
        nonlocal config
        new_config = load_config(config_file)
        applying["busy"] = True
        try:
            apply_config(
                new_config,
                policy=policy,
                manager=manager,
                screen_state=screen_state,
            )
        finally:
            applying["busy"] = False
        config = new_config
        print(f"[config] 已重新加载配置：{config_file}")
        print(f"[config] {describe(config)}")

    # 设置窗口：改动立即作用到策略和窗口管理器，窗口关闭时一次性写盘。
    settings_controller = SettingsController(
        config_provider=lambda: config,
        policy=policy,
        manager=manager,
        screen_state=screen_state,
        persist=persist,
    )
    settings_holder["controller"] = settings_controller
    settings_controller.dirtyChanged.connect(
        lambda dirty: print(
            "[settings] "
            + ("有改动未写盘，关闭窗口时保存" if dirty else "改动已写盘")
        )
    )

    settings_state: dict[str, SettingsWindow | None] = {"window": None}

    def apply_setting(name: str, value) -> None:
        settings_controller.apply(name, value)
        print(f"[settings] {name} -> {value}")

    def push_settings_config() -> None:
        window = settings_state["window"]
        if window is not None:
            window.bridge.configLoaded.emit(settings_controller.config_json())

    def open_settings() -> None:
        window = settings_state["window"]
        if window is None:
            window = SettingsWindow(dev=args.dev)
            settings_state["window"] = window
            bridge = window.bridge
            bridge.frontendReady.connect(lambda: print("[settings] 前端已就绪"))
            bridge.frontendReady.connect(push_settings_config)
            bridge.enabledChanged.connect(
                lambda value: apply_setting(SETTING_ENABLED, value)
            )
            bridge.doNotDisturbChanged.connect(
                lambda value: apply_setting(SETTING_DO_NOT_DISTURB, value)
            )
            bridge.privacyModeChanged.connect(
                lambda value: apply_setting(SETTING_PRIVACY_MODE, value)
            )
            bridge.displayScreenChanged.connect(
                lambda value: apply_setting(SETTING_DISPLAY_SCREEN, value)
            )
            bridge.closeRequested.connect(window.close)
            window.opened.connect(push_settings_config)
            window.closed.connect(settings_controller.flush)
        window.open()

    # 退出时设置窗口还开着：把还没写盘的改动补上。
    app.aboutToQuit.connect(settings_controller.flush)

    policy.doNotDisturbChanged.connect(lambda _enabled: persist())
    policy.muteChanged.connect(lambda _key, _muted: persist())

    policy.doNotDisturbChanged.connect(
        lambda enabled: print(f"[policy] 免打扰已{'开启' if enabled else '关闭'}")
    )
    policy.enabledChanged.connect(
        lambda enabled: print(f"[policy] 通知岛已{'启用' if enabled else '停用'}")
    )
    policy.burstDetected.connect(
        lambda key, name, count: print(
            f"[policy] 检测到 {name} 弹窗次数过多（{count} 条），已打断并弹出告示"
        )
    )
    policy.muteChanged.connect(
        lambda key, muted: print(
            f"[policy] {key} " + ("已设为短时间不弹出" if muted else "已恢复弹出")
        )
    )
    manager.actionTriggered.connect(
        lambda key, action_id: print(f"[action] {key} -> {action_id}")
    )

    if args.source == "fake":
        source: FakeNotificationSource | WinRTNotificationSource = (
            FakeNotificationSource()
        )
        schedule_fake_notifications(source, max(0, args.fake_count))
    else:
        source = WinRTNotificationSource()

    # 启动自检只对真实源有意义：假源读不到 win11toast 发出的通知。
    selfcheck: StartupSelfCheck | None = None
    if args.source == "winrt" and not args.no_startup_toast:
        selfcheck = StartupSelfCheck(parent=app)
        # 基线建立之后再发：基线之前的通知只会被当成历史通知，不会弹出来。
        manager.baselineEstablished.connect(lambda _count: selfcheck.start())

    controller = LiveController(
        source,
        manager,
        interval=args.interval,
        request_access=not args.no_request_access,
        snapshot_transform=selfcheck.feed if selfcheck is not None else None,
    )
    controller.statusChanged.connect(print_status)
    app.aboutToQuit.connect(controller.stop)

    # 卡片上的“删除”按钮：先隐藏横幅，再把这条通知从通知中心删掉。
    # 日志只记 native_id，不记标题和正文。
    manager.removeRequested.connect(
        lambda _key, native_id: controller.request_remove(native_id)
    )
    controller.removeFinished.connect(
        lambda native_id, ok: print(
            f"[remove] native_id={native_id} "
            + ("已从通知中心删除" if ok else "删除失败")
        )
    )

    if selfcheck is not None:
        app.aboutToQuit.connect(selfcheck.cancel)
        selfcheck.sent.connect(
            lambda app_id: print(f"[selfcheck] 已发送启动通知 app_id={app_id}")
        )
        selfcheck.passed.connect(
            lambda key: print(f"[selfcheck] 通过：已读回启动通知 {key}")
        )
        selfcheck.failed.connect(
            lambda reason: print(f"[selfcheck] 失败：{reason}", file=sys.stderr)
        )

    # 检查模式下不显示托盘，避免自动化验证时往系统托盘塞图标。
    tray: TrayController | None = None
    if not args.check and not args.no_tray:
        tray = TrayController()
        controller.statusChanged.connect(tray.set_state)
        controller.accessChecked.connect(
            lambda status: tray.show_message("通知权限", f"当前状态：{status}")
        )
        tray.pauseRequested.connect(controller.pause)
        tray.resumeRequested.connect(controller.resume)
        tray.checkAccessRequested.connect(controller.check_access_async)
        tray.openSettingsRequested.connect(open_notification_settings)
        tray.quitRequested.connect(app.quit)
        tray.doNotDisturbToggled.connect(policy.set_do_not_disturb)
        policy.doNotDisturbChanged.connect(tray.set_do_not_disturb)
        tray.reloadConfigRequested.connect(reload_config)
        tray.settingsRequested.connect(open_settings)
        if selfcheck is not None:
            selfcheck.passed.connect(
                lambda _key: tray.show_message("启动自检", "已成功读回启动通知")
            )
            selfcheck.failed.connect(
                lambda reason: tray.show_message("启动自检", f"未通过：{reason}")
            )
        tray.show()

    if args.check:
        manager.baselineEstablished.connect(
            lambda count: print(f"baseline={count}")
        )
        manager.shown.connect(
            lambda key: print(
                f"shown={key} visible={manager.visible_count} "
                f"prompt={manager.prompt_key}"
            )
        )
        manager.dismissed.connect(
            lambda key: print(
                f"dismissed={key} visible={manager.visible_count} "
                f"prompt={manager.prompt_key}"
            )
        )
        QTimer.singleShot(int(args.check_seconds * 1000), app.quit)

    controller.start()
    if args.settings:
        # 等事件循环起来再开窗口，避免窗口创建时 WebEngine 还没初始化完。
        QTimer.singleShot(400, open_settings)
    try:
        return app.exec()
    finally:
        controller.stop()
        # 先销毁窗口（连带 page），再由 main 释放共享 profile。
        manager.shutdown()
        window = settings_state["window"]
        if window is not None:
            window.shutdown()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_console()

    # 配置只在这里读一次：文件不存在时会写一份默认配置，方便用户直接改。
    config, config_file, created = ensure_config_file()
    print(
        f"[config] {'已创建默认配置' if created else '已加载配置'}：{config_file}"
    )
    print(f"[config] {describe(config)}")

    # 命令行参数优先于配置文件。
    if args.screen is None:
        args.screen = config.display_screen

    qt_argv = sys.argv if argv is None else [sys.argv[0], *argv]
    app = QApplication(qt_argv)
    app.setApplicationName("Pyisland Toast")

    try:
        if args.source == "demo":
            return run_demo(app, args)
        return run_live(app, args, config, config_file)
    finally:
        # 所有窗口和 page 都已销毁，这里才能安全释放共享 profile。
        release_profile()


if __name__ == "__main__":
    raise SystemExit(main())
