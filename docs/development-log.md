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

## 2026-12-29：真机端到端验证、win11toast 测试脚本与已知问题

### 本次完成

- 新增 `scripts/send_test_toast.py`：用 win11toast 发送测试通知，用来在真机上制造真实 Toast。
  - 默认用非阻塞的 `notify()` 连续发送；`--progress` 演示进度通知；`--blocking` 演示阻塞的 `toast()`。
  - 所有通知都带 `group`，`--clear --app-id <AUMID>` 只删除本脚本发送的那一组，不动其他应用的通知。
  - 使用空 `launch` 的 XML 模板，避免点击通知时打开浏览器；脚本不发送按钮。
  - win11toast 没有加入项目依赖，建议用 `uv run --no-project --with win11toast python scripts/send_test_toast.py` 运行。

### 真机验证

- 用脚本发送 3 条真实通知，同时运行 Pyisland Toast，屏幕顶部可以正常连续显示三条横幅。
- 用项目自己的 `WinRTNotificationSource` 回读，通知确实进入通知中心（10 → 12 条），测试后已用 `--clear` 清理。

### 发现的问题

- **无包身份进程发出的通知读不到应用信息**：`UserNotification.app_info` 本身直接抛 `OSError(22, '尚未实现')`（E_NOTIMPL），使用 win11toast 默认 notifier 和显式指定 PowerShell AUMID 都一样。
  - 影响：卡片显示“未知应用”并使用默认图标；去重键退化为 `unknown:<通知 ID>`（仍然唯一，不会误判重复）。
  - 现状：`extract_app()` 已按单条通知降级，不会中断整轮快照。
  - 结论：应用名和图标显示无法用这个脚本验证，需要用微信、手机连接等真实应用的通知验证。
  - 后续：M3 可以在 payload 里区分“来源未知”，或在托盘里提示无法识别来源的通知数量。

### win11toast 使用注意

- `toast()` 是阻塞的：会一直等到通知被点击、关闭或失败才返回，连发多条会卡在第一条；非阻塞发送用 `notify()`。
- 默认 XML 模板的 `launch="http:"` 会让点击通知时尝试打开浏览器。
- `clear_toast()` 支持只按 `group` 清理，但需要传入与发送时一致的 `app_id`。
- 默认 `app_id` 为 `Python`，本机可用；脚本额外准备了 PowerShell 的 AUMID 作为备选。

## 2026-12-29：M3-1 最小托盘与监听控制器

### 本次完成

- 新增 `pyisland_toast/controller.py`：`LiveController(QObject)` 把“通知源 + 轮询线程 + ToastManager”收成一个状态机。
  - 状态：`starting` / `listening` / `paused` / `denied` / `error` / `stopped`，通过 `statusChanged(state, detail)` 广播。
  - 接口：`start()`（重复调用幂等，不会起两个轮询线程）、`pause()`、`resume()`、`stop()`、`check_access_async()`。
  - 权限探测走后台线程（`_AccessProbe`），不阻塞 Qt 事件循环，结果由 `accessChecked(status)` 回传；查询异常时回传 `ERROR: ...` 而不是抛到主线程。
  - `resume()` 会先 `ToastManager.reset_baseline()`，恢复监听时不会把暂停期间攒下的历史通知一次性补弹出来。
- 新增 `pyisland_toast/tray.py`：`TrayController` 托盘菜单。
  - 菜单项：状态（只读文案）、暂停/继续监听、检查通知权限、打开通知设置、退出。
  - 图标由 `build_icon()` 用代码绘制，不依赖外部资源文件；`status_text()` / `can_pause()` 是纯函数，方便单测。
  - `set_state()` 只更新状态文案、暂停/继续按钮文案和托盘提示（tooltip），图标本身不变。
- `app.py` 改为通过 `LiveController` 驱动监听：托盘信号接到控制器的暂停/继续/检查权限，退出走 `app.quit()` 并在 `aboutToQuit` 里停止轮询线程；新增 `--no-tray`，检查模式（`--check`）默认不显示托盘。
- 新增 `tests/test_controller.py`（15 项）：控制器状态流转、权限被拒、重复启动、暂停后不再产生快照、恢复重置基线、后台权限查询成功与失败，以及托盘文案和菜单信号。

### 已验证

- `python -m unittest discover -s tests`：84 项全部通过（M2 的 69 项 + 新增 15 项）。
- `python -m compileall pyisland_toast tests scripts` 通过。
- 假源全链路回归（`--source fake --check --check-seconds 10`）：状态按 `starting → listening → stopped` 打印，3 条显示 + 2 条排队、关闭补位、全部自动消失，行为与 M2 一致。
- 托盘冒烟（独立短脚本，真实显示托盘图标约 3 秒）：`QSystemTrayIcon.isSystemTrayAvailable()` 为 `True`，状态文案随状态切换（`正在监听通知` → `未获得通知读取权限（DENIED）`），暂停/继续按钮文案对应正确，进程以 0 退出。

### 当前实现边界

- 托盘图标是静态的，没有按状态换色或叠加角标。
- 暂停期间的通知不会补弹；恢复后只对之后新出现的通知弹横幅。
- 权限被拒绝时托盘只提示状态并提供“打开通知设置”入口，不会替用户重新申请授权；授权后需要点“继续监听”重启轮询。
- 退出时托盘图标随进程结束消失，轮询线程由 `stop()` 等待结束；WebEngine 子进程是否完全回收没有单独实测。
- 托盘路径只做了约 3 秒冒烟，真实监听下长时间运行、反复暂停/继续的稳定性还没跑过。

### 下一步（M3-2 及以后）

1. 本地 JSON 配置：屏幕来源、最大数量、免打扰、隐私模式、忽略应用——具体口径还需要和用户确认。
2. 明确“仅隐藏”和“删除系统通知”两个关闭动作，并补 `user_action(notification_id, action_id)` 桥接接口。
3. 前端拆分 `NotificationCard.vue`、`useCardSize.js`、`theme.css`，并显示时间戳。
4. 覆盖技术方案 12.3 的真机矩阵。

## 2026-12-29：M3-1 补充 启动自检通知与 win11toast 依赖

### 本次完成

- `win11toast>=0.36.3` 保留为项目依赖（`pyproject.toml` + `uv.lock`），`.venv` 已安装。
- 新增 `pyisland_toast/startup_check.py`：启动自检。
  - 真实源（`winrt`）在通知基线建立之后，用 win11toast 发一条标题为“Pytoast正在运行”的通知，正文带 4 位十六进制自检码，用来确认读到的是本次启动发的那条。
  - 发送前先用 `clear_toast(app_id, group="pyisland-startup")` 清掉上一次运行留下的启动通知，避免每次启动都在通知中心攒一条；清理失败不影响发送。
  - `app_id` 先试 win11toast 默认的 `Python`，失败再退到 PowerShell 的 AUMID；全部失败时发 `failed` 信号，不影响主流程。
  - 在随后的快照里按“标题 + 自检码”确认读回：读回即 `passed`，15 秒内没读回或发送失败即 `failed`；结果打印到控制台，托盘模式下再用气泡提示一次。
  - 无包身份进程发出的通知读不到应用信息，所以自己的启动通知会在快照进入窗口管理器之前重新标成 `Pyisland Toast` 并补上托盘图标渲染出来的 PNG；其他应用的通知一律不改写。
- `controller.py` 增加可选的 `snapshot_transform`：快照交给 `ToastManager` 之前先过一遍转换函数（自检就挂在这里），并新增 `snapshotReceived` 信号；转换抛异常时回退到原始快照，不会让正常通知消失。
- `app.py` 接入自检：新增 `--no-startup-toast`；假源和 demo 源不发自检通知（假源读不到 win11toast 的通知）。
- `scripts/send_test_toast.py` 文档改为“win11toast 已是项目依赖”，运行方式改成 `uv run python scripts/send_test_toast.py`。
- 新增 `tests/test_startup_check.py`（20 项）、`tests/test_controller.py` 增加 2 项快照转换测试。

### 已验证

- `python -m unittest discover -s tests`：106 项全部通过。
- `python -m compileall pyisland_toast tests scripts` 通过。
- 真机（`--source winrt --check --check-seconds 12 --interval 2`）连续两次运行都输出：
  `[selfcheck] 已发送启动通知 app_id=Python` → `[selfcheck] 通过：已读回启动通知 pyisland.toast.startup|<通知 ID>|<创建时间>`，随后顶部弹出该横幅并自动消失；加清理逻辑后复跑同样通过。

### 当前实现边界

- 自检通知发出去后，Windows 自己会弹一条原生横幅，我们的通知岛会再弹一次卡片，两条内容相同，属预期。
- 自检只证明“读取 → 弹到顶部”这条链路通，不能证明真实应用的应用名和图标显示正确（那仍需用微信等真实应用验证）。
- 发送用的是 win11toast 默认的 `Python` 标识，没有包身份；将来打包成正式应用后需要换成自己的 AUMID，否则通知中心里这条通知仍归在 Python 名下。
- 超时固定 15 秒；轮询间隔 2 秒时通常第 1～2 次快照就能读回。
- 清理只针对 `group="pyisland-startup"`，不会动其他应用的通知。
- win11toast 0.36.3 在 Python 3.14 首次导入会打一条 `SyntaxWarning: 'return' in a 'finally' block`（第三方源码，无害）。

### 下一步（M3-2 及以后）

1. 本地 JSON 配置：屏幕来源、最大数量、免打扰、隐私模式、忽略应用——具体口径还需要和用户确认。
2. 明确“仅隐藏”和“删除系统通知”两个关闭动作，并补 `user_action(notification_id, action_id)` 桥接接口。
3. 前端拆分 `NotificationCard.vue`、`useCardSize.js`、`theme.css`，并显示时间戳。
4. 覆盖技术方案 12.3 的真机矩阵。

## 2026-12-31：M3-2 托盘免打扰、同来源刷屏拦截与真实图标

### 口径确认

之前“免打扰是全屏自动静默还是手动开关”一直没定，这次由用户拍板：

- 免打扰 = 托盘里的手动开关，不做全屏自动静默（全屏静默仍留在 M5）。
- 刷屏 = 同一来源短时间内弹窗过多时直接打断，并弹一条告示问是否设为短时间不弹出，按钮为“5分钟 / 半小时 / 一小时”。
- 图标直接用用户放在 `frontend/public/img/` 的 `PyislandLogo.png` / `PyislandLogo.ico`，不再用代码手绘占位。

### 本次完成

- 新增 `pyisland_toast/notify_policy.py`（`NotifyPolicy`）：
  - `decide(item, count=True)` 返回 `show` / `quiet` / `muted` / `burst`；免打扰开启时直接 `quiet` 且不计数。
  - 按 `source_key(item)` 分组限流，默认 10 秒内 5 条触发；打断后 latch 冷却 60 秒，冷却内不再重复发 `burstDetected`。
  - `count=False`（已有通知的内容更新）不计入限流，避免进度类通知被误判。
  - `mute_source(key, minutes)` / `unmute_source` / `reset` / `is_muted` / `muted_remaining`；`MUTE_CHOICES = ((5,"5分钟"),(30,"半小时"),(60,"一小时"))`。
- 新增 `pyisland_toast/icons.py`：`icon_path()` 依次在 `frontend/dist/img`、`frontend/public/img`、`img` 下找图标，`icon_data_url()` 转 Data URL；托盘 `build_icon()`、启动自检和前端默认图标都优先用真实文件，失败才退回代码绘制。
- 重写 `pyisland_toast/windows/toast_manager.py`：
  - 新增 `policy` 参数、`actionTriggered(key, action_id)` 信号和 `show_prompt(key, name, count)`（sticky 告示，key 为 `prompt:<来源>`）。
  - 告示文案：标题 `检测到<来源>弹窗次数过多`，正文 `是否要设为短时间不弹出？`，按钮动作 id 为 `mute:5` / `mute:30` / `mute:60`。
  - 新增通知走 `count=True`，更新走 `count=False`；被拦下的通知丢弃，并清掉队列里同来源的排队项。
  - 告示按钮点击会调用 `policy.mute_source()`，非 `mute:` 动作只转发信号。
- `bridge/toast_bridge.py` 新增 `userActionRequested(str, str)` 与 `@Slot(str, str) user_action`；`windows/toast_window.py` 新增 `actionTriggered` 并直连桥接。
- `tray.py` 新增可勾选的“免打扰”动作、`doNotDisturbToggled(bool)`、`set_do_not_disturb()`（只同步勾选、不发信号），tooltip 开启时显示“免打扰已开启”。
- `app.py` 创建 `NotifyPolicy` 传给 `ToastManager`，托盘与策略双向接线，并打印 `[policy] …` / `[action] …` 事件。
- `notifications/models.py` 的 `NotificationItem` 新增 `actions: tuple[tuple[str, str], ...]`，`to_payload()` 优先用它，为空时仍回退到默认“关闭”。
- `frontend/src/App.vue`：默认图标改成 `img/PyislandLogo.png`（加载失败只留渐变底块）；解析并渲染 payload 里的 `actions`（过滤掉 id 为 `close` 的默认项），点击后调用 `bridge.user_action(id, action.id)` 再走关闭流程；补了按钮样式和深浅色变量。
- 测试：新增 `tests/test_notify_policy.py`、`tests/test_icons.py`；`tests/test_toast_manager.py` 增加 `PolicyIntegrationTests`（免打扰、限流告示、只弹一次、更新不触发、其他来源不受影响、三个按钮、静默到期、排队项清理、未知动作不静默、普通卡片只转发信号）；`tests/test_controller.py` 增加托盘免打扰 3 项。

### 已验证

- `python -m compileall pyisland_toast tests scripts` 通过。
- `python -m unittest discover -s tests`：150 项全部通过（本轮之前 106 项 + 新增 44 项）。
- `npm run build` 成功，`frontend/dist/img/` 下已有 `PyislandLogo.png` 与 `PyislandLogo.ico`。
- 真机（`--source winrt --check --check-seconds 26 --interval 1 --no-startup-toast`，期间 `scripts/send_test_toast.py --count 8 --delay 0.3`）输出依次为：
  `shown` ×3 → `queued=unknown:73295` → `queued=prompt:未知应用` → `[policy] 检测到 未知应用 弹窗次数过多（5 条），已打断并弹出告示` → 清掉 3 条同来源横幅 → `shown=prompt:未知应用`；随后点击“一小时”得到 `[action] prompt:未知应用 -> mute:60` 与 `[policy] 未知应用 已设为短时间不弹出`，告示随即关闭。
- 测试通知已用 `scripts/send_test_toast.py --clear --app-id Python` 清理。
- 技术方案文档在提交前恢复为已提交版本，只叠加本轮 M3-2 内容（此前工作区里有一份未提交的重排版，会破坏行内代码和代码块标注，已弃用且未入库）。

### 真实运行中观察到的行为

- 告示会先进入等待队列（`queued=prompt:…`），等被拦下的横幅让出位置后才显示，所以触发瞬间顶部可能还是旧横幅，告示随后补位。
- 分组按应用名，而无包身份进程发出的通知应用名都是“未知应用”，因此**多个无包身份应用的通知会被算成同一来源**，可能误触发限流。有包身份的真实应用（微信等）按各自应用名分组，不受影响。
- 免打扰和静默期间到达的通知不补弹：它们已进入去重基线，关掉开关后只展示之后新出现的通知（已写进测试固定该行为）。

### 当前实现边界

- 阈值（5 条）、窗口（10 秒）和冷却（60 秒）是 `notify_policy.py` 里的常量，还没有接到配置文件。
- 免打扰开关和临时静默都只在内存里，进程重启后失效；托盘里暂时没有“解除某个来源静默”的入口。
- 告示被直接关掉时不做任何选择，该来源 60 秒内不再弹告示，到期后恢复展示。
- 限流只统计新增通知，同 key 的内容更新不计数。
- 告示按钮在窄卡片下的换行排版只做了链路验证，没有做真机视觉确认。

### 下一步

1. 本地 JSON 配置：屏幕来源、最大数量、隐私模式、忽略应用；顺便把限流阈值和免打扰状态持久化。
2. 明确“仅隐藏”和“删除系统通知”两个关闭语义（`user_action` 桥接接口已就位）。
3. 前端拆分 `NotificationCard.vue`、`useCardSize.js`、`theme.css`，并显示时间戳。
4. 覆盖技术方案 12.3 的真机矩阵，同时确认告示卡片的按钮排版。

## 2026-12-31：M3-2 补充 单窗口替换与共享 WebEngine profile

### 触发原因

- 真机运行时 Qt WebEngine 反复打印 `Release of profile requested but WebEnginePage still not deleted. Expect troubles !`（每销毁一个窗口一条）。原因是每个 `ToastWindow` 各建一个 `QWebEngineProfile(self)`，窗口销毁时 profile 先于 page 被删。
- 用户同时要求改变展示方式：新通知不再往旧通知下面排，而是在同一个窗口里显示，旧通知立刻消失。

### 本次完成

- 新增 `pyisland_toast/windows/webengine_profile.py`：
  - `shared_profile()`：应用级共享的 off-the-record profile（`NoPersistentCookies` + `NoCache`），窗口只创建 page。
  - `destroy_object()`：用 `shiboken6.delete` 立即销毁 Qt 对象（`deleteLater()` 在事件循环退出后不会被处理）。
  - `release_profile()`：在所有窗口销毁之后释放 profile。
- 重写 `pyisland_toast/windows/toast_manager.py` 为单窗口模型：
  - 只维护一个窗口实例和当前通知；新 key 直接 `present()` 替换内容并发出 `dismissed(旧 key)` + `shown(新 key)`，不播离场动画、不销毁窗口。
  - 移除等待队列、堆叠偏移、关闭补位、`max_visible` / `gap` 参数和 `queued` 信号；新增 `current_key` / `current_item` / `has_window` 与 `shutdown()`。
  - 告示优先：告示还在等用户选择时，普通通知直接丢弃，不会把告示顶掉。
  - 窗口关闭后保留实例，下次通知继续复用。
- `windows/toast_window.py`：改用共享 profile；`present()` 复用时重置 `_closed_emitted`；`_on_close_finished()` 只在 `_closing` 为真时关闭，避免迟到的离场回调关掉刚替换上来的新通知。
- `frontend/src/App.vue`：`handlePresent()` 先 `clearCloseTimer()`，取消上一条遗留的关闭回调。
- `app.py`：删除 `--max-visible`；检查模式不再打印 `queued`；退出时先 `manager.shutdown()`（demo 模式销毁窗口），再在 `main()` 的 `finally` 里 `release_profile()`；假源演示间隔从 700ms 调到 1500ms，方便看清连续替换。
- `tests/test_toast_manager.py` 按单窗口语义重写：替换、只创建一个窗口、偏移恒为 0、关闭后复用、告示优先、退出销毁与幂等，以及策略集成测试。
- 文档同步：README、技术方案（2.1、2.2、7.3、10.1、10.2、12.1、13、15）与本日志。

### 已验证

- `python -m compileall pyisland_toast tests scripts` 通过。
- `python -m unittest discover -s tests`：150 项全部通过。
- `npm run build` 成功。
- 真机（`--source winrt --check --check-seconds 24 --interval 1 --no-startup-toast`，期间 `scripts/send_test_toast.py --count 8 --delay 0.3`）：
  - 日志为 `shown` → `dismissed` → `shown` …，`visible` 始终不超过 1，没有 `queued`；
  - 第 5 条触发限流后窗口里直接换成告示，点击“5分钟”输出 `[action] prompt:未知应用 -> mute:5` 与 `[policy] 未知应用 已设为短时间不弹出`；
  - **stderr 为空，profile 警告不再出现**。
- 测试通知已用 `scripts/send_test_toast.py --clear --app-id Python` 清理。

### 当前实现边界

- 同一时间只显示最新一条：同一轮快照里到达多条时，只有最后一条会留在屏幕上，没有补弹。
- 告示在等待选择期间会丢弃普通通知（避免告示被顶掉），选择或关闭之后恢复正常。
- 共享 profile 是 off-the-record 的，不落盘 cookie 和缓存；多个窗口之间的隔离不再由 profile 提供（本项目只有一个窗口）。
- 退出阶段依赖 `shiboken6.delete` 立即销毁窗口；若该调用失败会退回 `deleteLater()`，此时解释器收尾阶段仍可能打印 profile 警告。
- 替换是内容瞬切，没有做交叉淡入淡出；旧通知的离场动画不再播放。

### 下一步

1. 本地 JSON 配置：屏幕来源、隐私模式、忽略应用；顺便把限流阈值和免打扰状态持久化。
2. 明确“仅隐藏”和“删除系统通知”两个关闭语义（`user_action` 桥接接口已就位）。
3. 前端拆分 `NotificationCard.vue`、`useCardSize.js`、`theme.css`，并显示时间戳。
4. 覆盖技术方案 12.3 的真机矩阵。

## 2026-12-31：卡片紧贴窗口边框，去掉阴影与模糊

### 本次完成

- `frontend/src/App.vue`：
  - `.stage` 去掉 16px padding 和 `--stage-padding`，`max-width` 直接等于卡片最大宽度；原生窗口边框现在紧贴卡片，不再多占一圈屏幕面积。
  - 卡片去掉 `box-shadow` 和 `backdrop-filter: blur()`，背景改为接近不透明（浅色/深色都是 0.97），保留 1px 边框和圆角。
  - 进出场动画只保留透明度变化（去掉 `translateY` 和 `scale`），避免位移被窗口边缘裁掉。
- 文档同步：技术方案 2.2、7.1、7.2、M1 验收和前端拆分计划里的阴影描述。

### 已验证

- `npm run build` 成功。
- `--source demo --check` 上报尺寸从 `570x89` 变为 `538x57`，正好少掉四周各 16px 的阴影 padding。
- `python -m unittest discover -s tests`：150 项通过（本次只改前端样式和文档）。

### 当前实现边界

- 卡片没有阴影，靠 1px 边框区分层次；深浅色主题下背景都接近不透明。
- 圆角四角是透明像素，但窗口命中区域仍是整个矩形（没有做 Region 裁剪）。
- 窗口距屏幕顶部仍是 12px（`TOP_MARGIN`），这次没有改。

## 2026-12-31：顶部边距从 12px 下移（最终 40px）

### 本次完成

- 用户反馈通知窗口太靠近屏幕上边缘，会挡住浏览器、IDE 等软件的工具栏。
- `pyisland_toast/windows/toast_window.py` 的 `TOP_MARGIN` 从 12 下移并补了注释说明原因；技术方案 7.2 的关键尺寸同步。
- 先按 48px 验证，提交前用户自行改成 **40px**，所以入库版本和文档都以 40px 为准（提交信息里写的 48px 与代码不一致，未改写历史）。

### 已验证

- 用 `top_center_rect()` 直接计算：主屏可用区域 `(0,0,1536x912)`、卡片 `538x57` 时，48px 对应窗口矩形 `(499,48,538x57)`；当前代码为 40px，实测告示窗口与通知窗口的 `y` 都是 40。
- `python -m unittest discover -s tests`：150 项通过；`--source demo --check` 正常上报 `538x57`。

### 当前实现边界

- 边距仍是代码里的常量，没有命令行参数；想再调直接改 `TOP_MARGIN`。
- `top_center_rect()` 内部也用同一个 `top_margin` 做宽高钳制（左右各减一次），边距调大后极窄屏幕上的最大宽度会跟着变小；本机 1536 宽下窗口最大 600px，不受影响。

## 2026-12-31：告示改到右上角独立窗口，不再挡通知、不再丢弃通知

### 本次完成

- 用户反馈：告示占着顶部通知窗口，既挡通知又导致通知被丢弃，要求把告示挪到右上角。
- `pyisland_toast/windows/screen_utils.py`：新增 `top_right_rect()`（可用区域右上角，距右边 `SCREEN_SIDE_MARGIN`、距顶部 `top_margin`）。
- `pyisland_toast/windows/toast_window.py`：新增 `anchor` 参数（`ANCHOR_TOP` 顶部居中 / `ANCHOR_TOP_RIGHT` 右上角），`_target_pos()` 按锚点选几何函数。
- `pyisland_toast/windows/toast_manager.py`：
  - 新增 `prompt_window_factory` 和告示状态（`prompt_key` / `prompt_item` / `prompt_visible` / `has_prompt_window`），通知窗口与告示窗口各自创建、各自复用。
  - 删除“告示优先就丢弃普通通知”的分支：`notify()` 里告示 key 自动转到告示窗口，普通通知照常显示。
  - `dismiss` / `dismiss_all` / `shutdown` / 屏幕变化 / `_on_action` 全部覆盖两个窗口。
  - 告示 payload 追加 `prompt: true` 与 `maxWidth: 340`（`PROMPT_MAX_WIDTH`）。
- `pyisland_toast/app.py`：传入右上角锚点的告示窗口工厂；检查模式日志加上 `prompt=<告示 key>`。
- `frontend/src/App.vue`：读取 `maxWidth`（内联设置 `--card-max-width`）和 `prompt`；告示卡片（`.card--prompt`）允许标题、正文换行并靠上对齐。
- `tests/test_toast_manager.py`：按“告示独立窗口”重写，新增告示独立窗口、通知不丢弃、告示互相替换、两个窗口独立关闭、`shutdown` 销毁两个窗口等用例。
- 文档同步：技术方案 7.3 / 新增 7.5 / 10.1 / 13 的 M3-2 补充二、README（功能、进度表、原理图、结构、已知限制）。

### 已验证

- `compileall` 通过；`unittest` 156 项通过；`npm run build` 成功。
- 真实窗口实测（主屏可用区域 `(0,0,1536x912)`）：告示窗口 `(1237,40,287x89)`，右边距 12px；通知窗口 `(667,40,201x57)`；两者不重叠，stderr 为空。
- 真机连发 8 条（`--source winrt --check`）：前 4 条在通知窗口依次替换，第 5 条触发限流后日志为 `shown=prompt:未知应用 visible=1 prompt=prompt:未知应用`——告示弹出时通知窗口仍有内容；stderr 为空。

### 当前实现边界

- 触发限流的那个来源仍受策略约束：告示弹出后进入 60 秒冷却（latch），冷却内该来源不再弹横幅。这是刷屏拦截本身，不是告示遮挡；其他来源不受影响。
- 告示卡片最大 340px、通知窗口最大 600px：屏幕可用宽度小于约 980px 时两者可能横向重叠，目前没有做避让。
- 告示窗口同样只有一个实例：不同来源先后触发限流时，后一条告示会顶掉前一条。

## 2026-12-31：M3-3 本地 JSON 配置与状态持久化

### 本次完成

- 口径确认（用户拍板）：配置文件放用户目录；范围是四项基础配置 + 免打扰 + 临时静默；生效方式为托盘“重新加载配置”（不做文件监听）；隐私模式只显示提示语。
- 新增 `pyisland_toast/config.py`：
  - `config_path()`：环境变量 `PYISLAND_TOAST_CONFIG` → `%APPDATA%\PyislandToast\config.json` → 用户目录兜底 → `cwd`。
  - `AppConfig` 数据类（`enabled` / `display_screen` / `privacy_mode` / `ignore_apps` / `do_not_disturb` / 限流三项 / `muted_sources`）与 JSON 字段名映射。
  - `from_dict()` 做类型校验（非法回退默认并警告，阈值 ≥2、秒数 ≥0.1，过期或非法的静默直接丢弃）、`to_dict()`、`active_mutes()`、`load_config()`、`save_config()`（先写 `.tmp` 再替换）、`ensure_config_file()`、`describe()`（一行摘要，不含通知正文）。
- `notify_policy.py`：
  - 新增 `DECISION_IGNORED`、总开关 `enabled`（`set_enabled` + `enabledChanged`）、`set_ignored_apps()`（比较用 casefold，保留原样大小写）、`set_burst_limits()`。
  - 静默到期改为绝对时刻（`mute_clock`），新增 `muted_sources()` / `restore_mutes(emit=False)` / `mute_source_until()`。
  - `decide()` 顺序：总开关 → 免打扰 → 忽略应用 → 临时静默 → 按来源限流（忽略的通知不计入刷屏次数）。
- `windows/toast_manager.py`：`set_privacy_mode()`（`PRIVACY_TITLE = "收到一条新通知"`，payload 只留 id，空 appName / 空 icon / 空 body / 空 actions）、隐私模式下告示用通用标题 `PROMPT_TITLE_PRIVACY`、`set_screen_mode()`。
- `windows/toast_window.py`：新增 `set_screen_mode()`，清掉固定屏幕并重新定位。
- `tray.py`：新增 `reloadConfigRequested` 信号和“重新加载配置”菜单项。
- `app.py`：
  - `--screen` 默认改为 `None`，不传时取配置里的 `displayScreen`（命令行仍优先）。
  - 启动时 `ensure_config_file()`，打印 `[config] 已创建默认配置/已加载配置：<路径>` 和一行摘要。
  - 新增模块级 `apply_config()` 与 `sync_config_from_policy()`；运行期 `persist()` 只在免打扰或静默变化时写盘，应用配置期间不重复写；`reload_config()` 由托盘触发并打印两行 `[config]`。
- 测试：新增 `tests/test_config.py`（默认值、`from_dict` 校验、读写往返、路径解析、`describe`、`apply_config`、回写往返），`tests/test_notify_policy.py` 增加总开关 / 忽略应用 / 静默持久化 / 限流参数，`tests/test_toast_manager.py` 增加隐私模式与屏幕策略下发，`tests/test_controller.py` 增加“重新加载配置”信号。
- 文档同步：技术方案 4 节模块、10.2 改为“已落地”并写清字段口径、13 节新增 M3-3、15 节 M3 顺序；README 功能、进度表、参数表、新增“配置文件”章节、原理图、项目结构、已知限制。

### 已验证

- `compileall` 通过；`unittest` **208 项通过**。
- 默认路径首次运行：`%APPDATA%\PyislandToast\config.json` 自动创建，内容为默认配置，摘要为 `启用=开 屏幕=cursor 隐私=关 忽略=0 免打扰=关 限流=5条/10秒 冷却=60秒 静默=0`。
- 临时配置（`privacyMode: true`、`ignoreApps: ["微信"]`、`displayScreen: "primary"`）跑 `--source fake --check`：5 条假通知只 `shown` 4 条，微信被忽略；配置文件 SHA256 前后一致（没有多余写盘）；stderr 为空。
- 临时配置预置未到期的 `mutedSources` 跑 `--source winrt --check`：摘要显示 `静默=1`，期间用 `scripts/send_test_toast.py --count 3` 连发 3 条真实通知，日志没有任何 `shown`（静默在重启后继续生效）；测试通知已用 `--clear --app-id Python` 清理。

### 当前实现边界

- 配置只在启动时读一次，不做文件监听；改完文件要在托盘点“重新加载配置”。
- 重载只影响之后展示的通知，已经显示的卡片不会按新的隐私模式改写。
- 托盘里没有“解除静默”“忽略应用”“总开关”的入口，只能改 JSON 后重载（静默也可以等它到期）。
- 忽略应用按应用名匹配（兼容 app_id）：无包身份通知的应用名都是“未知应用”，忽略它会连带忽略所有这类通知。
- 已过期的静默在读取时被丢弃，但不会立刻从文件里清掉，要等下一次保存配置。
- `enabled` 关闭或免打扰期间，轮询和去重照常进行，期间到达的通知不会补弹。
- 免打扰和静默的写盘目前只有单元测试覆盖（`sync_config_from_policy` + `save_config` 往返），端到端要等实际点一次托盘开关或告示按钮。

### 下一步

1. 明确“仅隐藏”和“删除系统通知”两个关闭语义（`user_action` 桥接接口已就位）。
2. 托盘补入口：解除静默、忽略应用选择、总开关。
3. 前端拆分 `NotificationCard.vue`、`useCardSize.js`、`theme.css`，并显示时间戳。
4. 覆盖技术方案 12.3 的真机矩阵。

## 2027-01-01：M3-4 两种关闭语义与 M3-5 前端拆分

### 口径确认

- 用户拍板：「删除系统通知」用并排两个按钮暴露（× 仅隐藏 + 🗑 隐藏并从通知中心删除），不做配置项切换；可选动作（打开来源应用、复制验证码）留到后续；12.3 真机矩阵本轮只记为未覆盖；托盘入口放到后续。

### 本次完成

M3-4 两种关闭语义：

- `notifications/models.py`：新增 `REMOVE_ACTION_ID = "remove"`；`to_payload()` 增加 `canRemove`（`native_id >= 0` 为真，本地告示为假）。
- `notifications/source.py`：`NotificationSource` 协议新增 `remove_notification(native_id) -> bool`（删除失败返回 `False`，不抛异常）。
- `notifications/winrt_source.py`：实现 `remove_notification`——先查权限（不是 `ALLOWED` 直接返回 `False` 并记 warning），再调用 `UserNotificationListener.remove_notification(native_id)`；类说明从“只做读取”改成“默认只读取，只有显式调用才删除”。`notifications/fake_source.py`：按 `native_id` 删除，找不到返回 `False`。
- `notifications/poller.py`：新增 `removeFinished(int, bool)` 信号与线程安全的 `request_remove()`：用 `asyncio.run_coroutine_threadsafe` 把删除协程投递到线程内事件循环；线程没起来、事件循环已关闭或源不支持删除时都回报 `False`。
- `controller.py`：`LiveController` 新增 `request_remove()` 和 `removeFinished` 转发；没有轮询线程时直接回报失败。
- `windows/toast_manager.py`：新增 `removeRequested(key, native_id)` 信号；`_on_action` 收到 `remove` 时按当前显示的通知取 `native_id`，告示 key、已不在窗口里的 key 和 `native_id < 0` 都不发请求；隐私模式 payload 同步带 `canRemove`。
- `app.py`：`manager.removeRequested` → `controller.request_remove`，`controller.removeFinished` 打印 `[remove] native_id=… 已从通知中心删除/删除失败`（不含正文）。
- 前端：卡片右侧并排两个按钮，🗑 只在 `canRemove` 为真时出现，点击后先 `user_action(id, "remove")` 再走原来的关闭流程。

M3-5 前端拆分与时间戳：

- 新增 `frontend/src/components/NotificationCard.vue`（单条卡片，只负责展示和冒泡点击）、`frontend/src/composables/useCardSize.js`（ResizeObserver + `requestAnimationFrame` 上报尺寸）、`frontend/src/styles/theme.css`（深浅色变量与进出场过渡，在 `main.js` 里全局引入）。
- `App.vue` 只保留桥接、当前通知状态、关闭计时和 payload 规范化；浏览器预览加 `?prompt=1` 可预览告示卡片。
- 时间戳显示在标题行右侧（`HH:MM`），告示卡片不显示，隐私模式仍显示。
- 文档同步：技术方案 5.2（payload 与桥接接口）、6.4（删除语义已落地）、9.2（组件边界）、12.3（矩阵未覆盖）、13 节新增 M3-4 / M3-5、15 节 M3 顺序；README 功能、进度表、测试数量、原理图、项目结构、已知限制。

### 已验证

- `compileall` 通过；`unittest` **225 项通过**（新增 17 项：模型 `canRemove`、假源按 id 删除、轮询线程删除成功 / 失败 / 未运行 / 源不支持、控制器转发、管理器 `removeRequested` 与隐私模式 `canRemove`、WinRT 删除的假 listener 测试）；`npm run build` 成功。
- 真机删除链路：用 win11toast 发一条测试通知 → 读到 `native_id=73955` → `remove_notification` 返回 `True` → 再次快照里已经没有这条（只删自己发的那一条）。
- 真实窗口 + 真实前端（假源）：DOM 里同时有 `remove` / `close` 两个按钮，时间戳文本 `00:41` 与通知创建时间一致；点击 🗑 后日志依次出现 `[action] … -> remove`、`[removeRequested] key=… native_id=101`、`[removeFinished] native_id=101 ok=True`，假源剩余 `[]`；点击 × 后假源仍剩 `[102]`（只隐藏、不删除）。

### 当前实现边界

- 删除是“尽力而为”：横幅一定隐藏，删除失败只在控制台记一行日志，不重新弹窗也不提示用户。
- 删除请求只对当前显示的那条通知有效；窗口里已经换成别的通知时，迟到的点击会被忽略。
- 隐私模式下卡片内容被隐藏，但删除按钮仍然出现（删的是系统通知本身）。
- 只按单条 `native_id` 删除，不做“清空全部”（`ClearNotifications` 会删掉其他应用的通知，仍然不做）。
- 时间戳取通知创建时间的本地 `HH:MM`，不做“几分钟前”这类相对时间。
- 12.3 真机矩阵未覆盖：多屏、100% / 150% 缩放、任务栏位置等场景本轮没测。

### 下一步

1. 托盘补入口：解除静默、忽略应用选择、总开关。
2. 可选动作：打开来源应用、复制验证码。
3. 覆盖技术方案 12.3 的真机矩阵。

## 2027-01-01：M3-6 设置窗口（Vue 页面、基础开关、关闭时写盘）

### 口径确认

- 用户拍板：设置界面形态用 Vue 页面（QWebEngine + 复用 `theme.css`）；第一版范围只含基础开关（总开关 `enabled`、免打扰 `doNotDisturb`、隐私模式 `privacyMode`、屏幕来源 `displayScreen`）；改动立即生效，关闭设置窗口时一次性写盘。
- 真机矩阵（技术方案 12.3）本轮明确不做；托盘里的“解除静默”入口和忽略应用选择界面仍然留后续。

### 本次完成

- `bridge/settings_bridge.py`：`SettingsBridge`（对象名 `settingsBridge`），slot `frontend_ready` / `set_enabled` / `set_do_not_disturb` / `set_privacy_mode` / `set_display_screen` / `request_close`；信号 `configLoaded(str)` 回传当前配置 JSON，字段名和 `config.json` 一致。
- `settings_controller.py`：`SettingsController.apply()` 立即作用到策略和窗口管理器（`policy.set_enabled()` / `policy.set_do_not_disturb()` / `manager.set_privacy_mode()` / `manager.set_screen_mode()` + `screen_state`），并同步内存 `AppConfig`；应用期间 `deferring` 为真，`app.py` 的 `persist()` 会跳过写盘；`flush()` 在窗口关闭或退出时一次性写盘。非法屏幕来源和未知设置项直接忽略，既不改状态也不写盘。
- `windows/settings_window.py`：`SettingsWindow` 普通带框窗口（标题“Pyisland Toast 设置”，默认 460×440），page 复用 `shared_profile()`；实例只建一次、关闭后隐藏、再次打开复用；`open()` 居中并重推配置；`shutdown()` 用 `destroy_object()` 在 `release_profile()` 之前销毁。
- `tray.py`：新增“设置…”菜单项（`_preferences_action`）与 `settingsRequested` 信号，位置在“免打扰”之后。
- `app.py`：`--settings` 启动后直接打开设置窗口；托盘 `settingsRequested` 接线；设置窗口关闭或 `aboutToQuit` 时补写配置；退出前销毁设置窗口。
- 前端：新增 `settings/SettingsApp.vue`（三行开关 + 显示屏幕分段按钮 + “关闭”）与 `settings/SwitchControl.vue`；`main.js` 按 `?view=settings` 静态分支到设置页，加 `settings-view` 类并换标题；`theme.css` 补 `--page-bg` / `--row-bg` / `--divider` / `--switch-off` / `--switch-thumb`。
- 文档同步：技术方案第 4 节结构、10.3 设置窗口、13 节 M3-6、15 节提交状态与顺序；README 功能、进度表、命令行参数、项目结构、测试数量、已知限制。

### 已验证

- `compileall` 通过；`unittest` **243 项通过**（新增 18 项：桥接 5 项、设置控制器 12 项、托盘“设置…”信号 1 项）；`npm run build` 成功。
- 真实窗口 + 真实前端（窗口管理器用假对象，不读写用户真实配置）：页面 4 行、3 个开关；点三个开关和“主屏幕”后依次收到 `enabled=False`、`dnd=True`、`privacy=True`、`screen=primary`，策略与窗口管理器状态同步变化；开关自身 `aria-checked` 由 `true` 变 `false`，分段按钮高亮从“跟随鼠标”变“主屏幕”。
- 写盘时机：窗口打开期间写盘 0 次（`dirty=True`）；点“关闭”后窗口隐藏、写盘 1 次、`dirty` 归零；再关一次不重复写。
- 冒烟：`--source fake --check --check-seconds 8 --fake-count 2 --interval 1 --settings` 输出 `[settings] 前端已就绪`，通知照常 `shown` / `dismissed`，退出时 stderr 为空（没有 profile 释放警告）。

### 当前实现边界

- 隐私模式只影响之后展示的通知，已经显示的卡片不会改写。
- 设置窗口打开期间用托盘切免打扰或点告示按钮，照常立即写盘（写的是包含设置改动的最新状态）；只有设置窗口里的改动会推迟到窗口关闭或退出。
- 第一版没有“忽略应用”“限流参数”“解除静默”的界面，仍然靠手改 `config.json` 后托盘“重新加载配置”。
- 设置窗口默认 460×440、可拖拽缩放（内容超出时页面滚动），没有做多屏 DPI 专门适配。
- 前端设置页没有自动化测试，只做了上面的人工点击验证。

### 下一步

1. 托盘补入口：解除静默、忽略应用选择。
2. 可选动作：打开来源应用、复制验证码。
3. 覆盖技术方案 12.3 的真机矩阵。
4. M4 打包分发：PyInstaller/Nuitka、sparse package、开机自启、自检通知换成自己的 AUMID。

### 提交与收尾

- 提交：`7a1f191`（M3-6 后端接线与测试）、`8278219`（M3-6 设置页前端与文档），连同 M3-4 `990d1af`、M3-5 `51539c9` 一起推送到 `origin/main`。
- 今天的开发到此为止；下次从上面「下一步」里的托盘入口或 M4 打包分发继续。

## 2027-01-01：M3-7 卡片上滑与滚轮关闭（普通卡片与告示卡片）

### 口径确认

- 用户拍板：增加卡片关闭方式——鼠标放到卡片上向上滑动即可关闭，不用按关闭键；免打扰提醒（刷屏告示）卡片同理。随后补充：指针放在窗口上向上滚滚轮也能关闭。

### 本次完成

- `frontend/src/components/NotificationCard.vue`：新增上滑关闭和滚轮关闭两种手势。普通卡片和告示卡片共用这个组件，所以两边同时生效。
- 关闭语义不变：滑动关闭仍然发 `close` 事件（`user_close` → 窗口隐藏），等同于点 ×——只隐藏横幅，不删除系统通知；告示关闭后 60 秒冷却照旧。后端没有改动。
- 手感：只认向上位移（向下拖不动），拖动时卡片跟着上移并按距离降低不透明度（最低 0.4），光标变 `grabbing` 并禁用文字选中；阈值是卡片高度的 35%，钳制在 24~72 像素，小于 3 像素的抖动不算拖动。
- 松手：没过阈值用 Web Animations API 回弹；过阈值先滑出窗口上沿（120ms）再发 `close`。
- 滚轮关闭：监听 `window` 的 `wheel`（`passive: false`），指针只要在窗口范围内（包括按钮上）向上滚，就把位移累加到同一个阈值，超过就关闭；向下滚可以把位移减回去，停止滚动 220ms 后回弹。鼠标滚轮一格约 100 像素，所以一格就能过阈值；捏合缩放（`ctrlKey`）不参与，避免误关。
- 防误触与安全：在按钮、链接上按下不启动拖动（×、🗑 和告示的“5分钟 / 半小时 / 一小时”照常可点）；拖动或滑出期间被新通知顶掉时放弃拖动、不发 `close`，避免把新通知关掉；组件卸载时清理 window 级监听。
- × 按钮的 `title` 补了“也可以在卡片上向上滑动，或向上滚滚轮”的说明。
- 文档同步：技术方案第 4 节结构说明、9.5 上滑与滚轮关闭、13 节 M3-7、15 节提交状态与顺序；README 功能、进度表、项目结构、已知限制。

### 已验证

- `npm run build` 成功。
- 真实窗口 + 真实前端，用合成 `PointerEvent` 模拟鼠标按住上滑：
  - 普通卡片（高 57.4px，阈值 24px）：上滑 10px 不关闭；从 × 按钮起拖 80px 不关闭；卡片上滑 60px 关闭（收到 `user_close`）；向下滑 60px 不关闭。
  - 告示卡片（高 89.2px，阈值 31px）：动作按钮仍可点（收到 `prompt:测试应用` / `mute:5`）；上滑 60px 关闭。
  - 拖动中的视觉状态：卡片带 `card--dragging`、计算样式 `translateY(-60px)`、不透明度 0.4。
- 滚轮（合成 `WheelEvent`）：上滚一格（-100）关闭；小幅上滚（-10）只位移（`translateY(-10px)`、不透明度约 0.9）并在停止后回弹、不关闭；向下滚一格不关闭；在 × 按钮上上滚也关闭；告示卡片上滚关闭。
- 真实系统滚轮：指针移到卡片中间后用 Win32 `mouse_event` 发滚轮事件，同样触发关闭——说明系统滚轮能一路传到页面，不需要在 Qt 侧另外转发。

### 当前实现边界

- 上滑和滚轮关闭都只等于 ×：不会删除通知中心里的通知，要删除仍然点 🗑。
- 卡片紧贴窗口边框，上滑时会被窗口上沿裁掉（看起来是从上沿滑出去），窗口本身不跟着移动。
- 拖动只支持向上滑，向下和横向拖动不会关闭卡片；滚轮向下滚只会把位移减回去；两者都只按位移判定，没有做速度判定。
- 鼠标滚轮一格约 100 像素、已经超过阈值，所以滚一格就关；触控板小幅滚动不会立刻关。
- 前端没有自动化测试，手势只做了上面的人工验证。

### 下一步

1. 托盘补入口：解除静默、忽略应用选择。
2. 可选动作：打开来源应用、复制验证码。
3. 覆盖技术方案 12.3 的真机矩阵。
4. M4 打包分发：PyInstaller/Nuitka、sparse package、开机自启、自检通知换成自己的 AUMID。

### 提交与收尾

- 提交：`70074ee`（M3-7 卡片上滑与滚轮关闭的前端改动），文档与开发日志随后单独提交，两个提交一起推送到 `origin/main`。
- 本轮只改了前端一个文件（`NotificationCard.vue`）：Python 侧没有改动，243 项单元测试不受影响；`frontend/dist/` 是构建产物，不入库。

