# Pyisland Toast 开发日志

## 2026-12-28：M0/M1 顶部窗口与 Vue 卡片骨架完成

### 本次完成

- 确认旧代码仍保留在 Git 历史和远程 `main` / `dev` 分支中，当前工作区按“推倒重来”的方向重建。
- 新增 WinRT 通知读取诊断脚本 `scripts/check_winrt_notifications.py`，验证普通 Python 进程在无 Windows 包身份时也可能已经拥有通知监听权限，并能读取 Toast 文本、应用名、包族名和通知 ID。
- 完成 M0：
  - `pyisland_toast/windows/screen_utils.py`：屏幕选择和顶部居中几何计算。
  - `pyisland_toast/windows/native_win32.py`：补充 `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`。
  - `pyisland_toast/app.py`：支持 `--screen`、`--duration`、`--check` 等启动参数。
- 完成 M1：
  - 建立 `frontend/` Vue 3 + Vite 工程。
  - 复用 Qt 官方 `qwebchannel.js` 到 `frontend/public/vendor/`。
  - 新增 `ToastBridge`，打通 Python 与 Vue 的展示、关闭、尺寸上报和前端就绪流程。
  - `ToastWindow` 改为 `QWebEngineView + QWebChannel`，支持透明背景、顶部居中、尺寸钳制、自动关闭和离场动画。
  - 卡片样式经过多轮调整：浅色/深色主题、紧凑长条布局、左侧应用图标、右侧上下两行标题与正文、最右侧关闭按钮。
  - 新增 `--debug-bounds` 调试模式，用红色虚线观察 QWebEngine/原生窗口实际边界。
- 更新技术方案，记录 Python 3.14、WinRT 4.x、桥接协议、鼠标命中测试和 M2 拆分方向。
- 提交 `87c03c1` 并推送到 GitHub `main` 分支。提交前通过 Python 编译检查和 `npm run build`。

### 已验证环境

- Windows + PowerShell 7.6.4。
- 项目虚拟环境：Python 3.14.7。
- PySide6 6.12.1。
- `winrt-runtime` 4.2.1。
- `winrt-Windows.*` 命名空间包：`4!10.0.28000.3231`。
- Node.js 22.23.2、npm 10.9.8、Vite 8.4.6。
- 单屏环境下验证过顶部定位、逻辑 DPI 坐标、尺寸变化、关闭动画和调试边框。
- WinRT 诊断脚本曾读取到十余条系统 Toast；个别系统应用的 `AppInfo` 读取会抛出 `OSError(22, '尚未实现')`，脚本已按单条通知隔离异常。

### 当前实现边界

- `app.py` 仍使用内置 Demo 数据，尚未接入正式通知服务。
- 目前是“一个窗口展示一条通知”，还没有队列、多窗口堆叠、通知更新合并和应用图标读取。
- 前端主题通过 `prefers-color-scheme` 媒体查询实现；Windows 运行时切换主题后的实时跟随仍需验证，必要时改用 `QGuiApplication.styleHints().colorScheme()` 主动同步。
- 当前没有设置、托盘、开机自启、安装包和 sparse package 身份。
- `frontend/dist/` 是构建产物，不提交 Git；运行生产模式前需要先执行 `npm run build`。

### 鼠标穿透结论

- `Qt.WindowTransparentForInput`、顶层 `WA_TransparentForMouseEvents` 和 Win32 `WS_EX_TRANSPARENT` 都是整窗或整个控件子树穿透，不会只忽略 CSS 透明像素。
- Win32 分层窗口在特定绘制方式下可按 alpha/color-key 做命中测试，但 Qt + QWebEngine/Chromium 链路不能简单依赖“网页透明区域自动穿透”。
- M1 未开启整窗穿透，因此关闭按钮可点击；卡片外围用于阴影的 padding 仍属于原生窗口命中区域。
- M2 继续采用“一条通知一个窗口 + 尽量小的阴影 padding”。如果后续必须让卡片外阴影区域完全穿透，再评估原生 Region 裁剪或基于鼠标位置动态切换 `WS_EX_TRANSPARENT`。

### M2 建议下一步

1. 新增 `notifications/models.py`，定义 `AppInfo`、`NotificationItem` 和稳定去重键。
2. 将诊断脚本中的权限检查、ToastGeneric 文本解析和单条异常隔离迁移到 `WinRTNotificationSource`。
3. 使用独立 QThread + asyncio 事件循环或 `asyncio.run` 轮询快照，通过 Qt Signal 回到 UI 线程；首次快照只建立基线。
4. 新增 `ToastManager` 和窗口池，实现最多显示数量、等待队列、关闭补位、重复通知更新和自动消失。
5. 明确“仅隐藏横幅”和“调用 `RemoveNotification` 删除系统通知”的区别，不把二者绑定到同一个关闭按钮。

## 2026-12-28：M2 通知服务、队列与多窗口堆叠完成

### 本次完成

- 新增 `pyisland_toast/notifications/`：
  - `models.py`：`AppInfo`、`NotificationItem`（frozen + slots）、`make_key()`、`estimate_duration_ms()` 与桥接 payload 序列化；`key = app_id + native_id + creation_time`。
  - `dedupe.py`：`diff_snapshots()` 与 `NotificationTracker`。首次快照只建立基线；只保留“当前快照”而不是“历史见过的所有 key”，因此通知删除后以相同 key 重建会重新识别为新增。
  - `source.py`：`NotificationSource` 协议、权限状态常量和 `NotificationAccessError`。权限缺失必须显式报错，不能把空列表当成“没有通知”。
  - `winrt_source.py`：从诊断脚本迁移权限查询/申请、`ToastGeneric` 文本解析和单条异常隔离；新增按 `app_id` 缓存的应用图标 Data URL，读取失败最多重试 3 次。
  - `fake_source.py`：线程安全的内存假源，用于单元测试和演示。
  - `poller.py`：`NotificationPollThread`，独立 `QThread` + 线程内 asyncio 轮询，通过 Qt Signal 把快照发回 UI 线程；权限撤销时停止并给出状态说明。
- 新增 `pyisland_toast/windows/toast_manager.py`：最多同时显示 3 条、等待队列、按屏幕分组的纵向堆叠、关闭补位、同 key 原地更新、屏幕热插拔后重排。窗口通过 `window_factory` 注入，便于在不启动 WebEngine 的情况下做单元测试。
- `ToastWindow` 调整：
  - 新增 `closed` 与 `contentResized` 信号，并把 `request_dismiss()` 变成公开方法。
  - 支持 `set_screen()` 固定屏幕、`set_stack_offset()` 堆叠偏移和 180ms 位移动画。
  - 首次收到前端尺寸前保持隐藏，1.2 秒兜底显示，避免出现错误尺寸的方块。
  - 支持 `sticky`：不自动关闭，但保留 5 分钟最终兜底；离场动画没有回调时 1.5 秒强制关闭。
  - 屏幕信号改用 lambda 连接，避免 Qt 把 `QRect` 当成 `reposition()` 的参数传入。
- `app.py` 增加 `--source {winrt,fake,demo}`（默认 `winrt`）、`--interval`、`--max-visible`、`--no-request-access`、`--fake-count`、`--check-seconds`。live 模式下关闭最后一条横幅不再退出进程，退出时会停止轮询线程。
- 新增 `tests/`（标准库 `unittest`，没有引入 pytest）：模型、去重、WinRT 解析（假对象，不导入 winrt）、假源、轮询线程和 ToastManager，共 69 项。

### 已验证

- `python -m unittest discover -s tests`：69 项全部通过。
- `python -m compileall pyisland_toast tests scripts` 通过。
- 真实源只读验证：权限 `ALLOWED`，10 条通知全部解析成功、0 条跳过；手机连接读到图标，个别系统应用没有 logo 时使用默认图标。
- 真实源 + `NotificationPollThread` 无界面验证：1 秒间隔拿到 4 次快照，线程可以干净停止。
- 假源全链路（真实 WebEngine 窗口）：基线不弹历史通知，3 条显示 + 2 条排队，关闭后补位，全部自动消失后进程正常退出。
- demo 模式回归：前端仍然上报 `570x89`，窗口按上报尺寸收缩。

### 当前实现边界

- 关闭横幅只隐藏我们自己的窗口，不调用 `RemoveNotification`；“删除系统通知”留给 M3。
- 真实通知弹横幅的端到端还没有在真机上跑过：解析与轮询已验证，完整弹窗只用假源验证过。
- 权限被拒绝或撤销后轮询会停止，需要重启进程；M3 托盘再提供恢复入口。
- 前端仍是单卡片，没有使用 payload 里的 `timestamp` 和 `actions`；`sticky` 还没有验证码、通话类识别。
- 多窗口各自创建 `QWebEngineProfile`，3 条上限下的内存占用没有实测。
- 主题实时跟随和多屏不同缩放的矩阵仍未覆盖。
- `cursor` 策略下，屏幕热插拔或主屏变化时会把可见横幅重新选到鼠标所在屏幕。

### M3 建议下一步

1. 最小托盘：暂停/恢复监听、权限状态、打开通知设置、退出并清理轮询线程与 WebEngine 进程。
2. 本地 JSON 配置：屏幕来源、最大数量、免打扰、隐私模式、忽略应用。
3. 明确“仅隐藏”和“删除系统通知”两个动作，并补 `user_action(notification_id, action_id)` 桥接接口。
4. 前端拆分 `NotificationCard.vue`、`useCardSize.js`、`theme.css`，并显示时间戳。
5. 覆盖技术方案 12.3 的真机矩阵：多屏、100%/125%/150% 缩放、任务栏位置、微信/QQ/邮件等模板。
