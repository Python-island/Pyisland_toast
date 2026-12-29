"""用 win11toast 发送测试通知。

用途：给 Windows 通知中心制造几条真实 Toast，用来验证 Pyisland Toast
能否在屏幕顶部收到并展示它们。

win11toast 已经是项目依赖（同时用于启动自检），直接用项目环境运行：

    uv run python scripts/send_test_toast.py
    uv run python scripts/send_test_toast.py --count 5 --delay 1
    uv run python scripts/send_test_toast.py --progress
    uv run python scripts/send_test_toast.py --blocking
    uv run python scripts/send_test_toast.py --clear --app-id Python

也可以在任意已安装 win11toast 的环境里直接运行：

    python scripts/send_test_toast.py

行为说明：

- 默认用 ``notify()``，它是非阻塞的，发完立即返回，适合连续发多条。
- ``toast()`` 会一直等到通知被点击、关闭或失败才返回，所以只在
  ``--blocking`` 演示里使用。
- win11toast 默认 XML 的 ``launch="http:"`` 会让点击通知时打开浏览器，
  这里换成空 launch，避免误点弹浏览器；脚本也不发送按钮。
- 所有通知都带 ``group``，``--clear`` 只会删除本脚本发的这一组，
  不会动其他应用的通知。
"""

from __future__ import annotations

import argparse
import sys
import time

# 常见的备用应用标识：普通 Python 进程没有包身份时，"Python" 可能未注册。
POWERSHELL_APP_ID = "Microsoft.WindowsPowerShell_8wekyb3d8bbwe!Microsoft.WindowsPowerShell"

# 与 win11toast 默认模板结构一致，只把 launch 置空，避免点击通知时打开浏览器。
SAFE_XML = """
<toast activationType="protocol" launch="" scenario="{scenario}">
    <visual>
        <binding template='ToastGeneric'></binding>
    </visual>
</toast>
"""

SAMPLES = (
    ("Pyisland Toast 测试", "短正文"),
    ("Pyisland Toast 测试", "中等长度的正文，用来观察卡片宽度是否跟随内容收缩。"),
    (
        "Pyisland Toast 测试",
        "这是一段很长的正文，用来观察卡片在最大宽度下是否单行省略："
        + "通知岛测试内容，" * 8,
    ),
)

DEFAULT_GROUP = "pyisland-test"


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
    parser = argparse.ArgumentParser(description="用 win11toast 发送测试通知")
    parser.add_argument("--count", type=int, default=3, help="连续发送几条通知，默认 3。")
    parser.add_argument(
        "--delay", type=float, default=1.5, help="两条通知之间的间隔秒数，默认 1.5。"
    )
    parser.add_argument(
        "--app-id",
        default=None,
        help="通知使用的应用标识；默认先试 win11toast 的 Python，再试 PowerShell。",
    )
    parser.add_argument("--title", default=None, help="自定义标题，默认使用内置示例。")
    parser.add_argument("--body", default=None, help="自定义正文，默认使用内置示例。")
    parser.add_argument(
        "--long", action="store_true", help="使用长停留时间（duration=long）。"
    )
    parser.add_argument(
        "--progress", action="store_true", help="改为发送一条会逐步更新的进度通知。"
    )
    parser.add_argument(
        "--blocking",
        action="store_true",
        help="改用阻塞的 toast()，等待通知被点击或自动消失。",
    )
    parser.add_argument(
        "--clear",
        action="store_true",
        help="删除本脚本发送的通知（必须同时指定 --app-id）。",
    )
    parser.add_argument(
        "--group",
        default=DEFAULT_GROUP,
        help=f"通知分组标识，默认 {DEFAULT_GROUP}。",
    )
    return parser.parse_args(argv)


def send_first_with_fallback(send, candidates: tuple[str, ...]) -> str:
    """第一次发送时逐个尝试 app_id，返回第一个可用的。

    ``send`` 接收一个 app_id 并完成发送；发送失败时抛异常。
    """
    errors: list[tuple[str, Exception]] = []

    for app_id in candidates:
        try:
            send(app_id)
        except Exception as exc:  # noqa: BLE001 - 需要展示每个候选的失败原因
            errors.append((app_id, exc))
            print(f"[warn] app_id={app_id!r} 不可用：{exc!r}", file=sys.stderr)
            continue
        print(f"[info] 使用 app_id={app_id!r}")
        return app_id

    print("没有可用的 app_id，请用 --app-id 指定一个已注册的应用标识。", file=sys.stderr)
    for app_id, exc in errors:
        print(f"  {app_id}: {exc!r}", file=sys.stderr)
    raise SystemExit(1)


def send_plain(notify, args: argparse.Namespace, candidates: tuple[str, ...]) -> None:
    """连续发送若干条普通通知。"""
    resolved: str | None = None
    total = max(0, args.count)

    for index in range(total):
        sample_title, sample_body = SAMPLES[index % len(SAMPLES)]
        title = args.title or sample_title
        body = args.body or sample_body

        def send(app_id: str, *, title=title, body=body, index=index) -> None:
            notify(
                title=title,
                body=body,
                app_id=app_id,
                duration="long" if args.long else None,
                xml=SAFE_XML,
                group=args.group,
                tag=f"{args.group}-{index}",
            )

        if resolved is None:
            resolved = send_first_with_fallback(send, candidates)
        else:
            send(resolved)

        print(f"已发送 {index + 1}/{total}：{title} | {body[:24]}")

        if index + 1 < total:
            time.sleep(max(0.0, args.delay))


def send_progress(notify, update_progress, args: argparse.Namespace, candidates: tuple[str, ...]) -> None:
    """发送一条进度通知并逐步更新。"""

    def send(app_id: str) -> None:
        notify(
            progress={
                "title": "下载测试",
                "status": "准备中...",
                "value": "0",
                "valueStringOverride": "0/10",
            },
            app_id=app_id,
            xml=SAFE_XML,
            group=args.group,
        )

    app_id = send_first_with_fallback(send, candidates)

    steps = 10
    for step in range(1, steps + 1):
        time.sleep(0.6)
        update_progress(
            {"value": step / steps, "valueStringOverride": f"{step}/{steps}"},
            app_id=app_id,
        )

    update_progress({"status": "完成！"}, app_id=app_id)
    print("进度通知已更新完成。")


def send_blocking(toast, args: argparse.Namespace, candidates: tuple[str, ...]) -> None:
    """演示阻塞的 toast()：等待通知被点击、关闭或失败。"""

    def on_click(activated: object) -> None:
        print(f"通知被点击：{activated!r}")

    def send(app_id: str) -> None:
        result = toast(
            title=args.title or "Pyisland Toast 测试",
            body=args.body or "点击这条通知，或等它自动消失。",
            on_click=on_click,
            app_id=app_id,
            xml=SAFE_XML,
            group=args.group,
        )
        print(f"toast() 返回：{result!r}")

    print("toast() 正在等待通知被点击或自动消失……")
    send_first_with_fallback(send, candidates)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_console()

    try:
        from win11toast import (
            DEFAULT_APP_ID,
            clear_toast,
            notify,
            toast,
            update_progress,
        )
    except ImportError as exc:
        print("缺少 win11toast，请先同步项目依赖：", file=sys.stderr)
        print("  uv sync", file=sys.stderr)
        print(f"原始错误：{exc!r}", file=sys.stderr)
        return 2

    if args.clear:
        if not args.app_id:
            print(
                "--clear 需要同时指定 --app-id，避免误删其他应用的通知。",
                file=sys.stderr,
            )
            return 2
        clear_toast(app_id=args.app_id, group=args.group)
        print(f"已清除 app_id={args.app_id!r} 下 group={args.group!r} 的通知。")
        return 0

    candidates = (
        (args.app_id,) if args.app_id else (DEFAULT_APP_ID, POWERSHELL_APP_ID)
    )

    try:
        if args.progress:
            send_progress(notify, update_progress, args, candidates)
        elif args.blocking:
            send_blocking(toast, args, candidates)
        else:
            send_plain(notify, args, candidates)
    except KeyboardInterrupt:
        print("\n已中断。")
        return 130

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
