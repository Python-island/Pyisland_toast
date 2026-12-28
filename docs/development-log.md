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
