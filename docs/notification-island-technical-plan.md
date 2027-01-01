# Pyisland Toast 技术方案：Windows 顶部通知岛

> 技术栈：Python 3.14、PySide6 6.12.1、Qt WebEngine、QWebChannel、Vue 3、Vite、WinRT `winrt-runtime` 4.x / `UserNotificationListener`。
>
> 目标形态：Windows 专用、类似手机顶部通知横幅；窗口宽度随通知内容自适应，支持不同 DPI、分辨率和多显示器。

更新日期：2026-12-31

> 当前进度：M0 顶部窗口骨架、M1 Vue 自适应卡片、M2 通知服务/队列/多窗口堆叠、M3-1 最小托盘/监听控制器/启动自检和 M3-2 托盘免打扰/同来源刷屏拦截/真实图标均已完成；展示方式已按用户要求改为**单窗口替换**（新通知立刻顶掉旧通知，队列与堆叠已移除）并改用应用级共享 WebEngine profile。M0/M1 首个重构提交为 `87c03c1`，M3-1 为 `0b51f08` 与 `7d90617`；开发过程见 [`development-log.md`](./development-log.md)。

---

## 1. 先明确能力边界，避免方向性返工

### 1.1 能做到的事

- 申请系统通知读取权限后，读取 Windows 通知中心中的 Toast 通知。
- 获取来源应用、标题、正文、图标、通知 ID、创建时间等信息。
- 在屏幕顶部显示自定义 PySide6 + Vue 通知窗口。
- 支持多显示器、高 DPI、宽度自适应；同一时间只显示最新一条通知。
- 支持关闭当前横幅、删除系统通知、打开来源应用或执行我们自己定义的操作。

### 1.2 不能直接做到或需要额外方案的事

1. **UserNotificationListener 是“通知读取/同步 API”，不是完整的通知交互代理。**

   它可以读取通知、监听通知变化、删除通知，但不能保证直接触发原通知里的“回复”“同意”“拒绝”等按钮动作，也不能完整托管原应用的输入框。

   我们可以做自己的按钮，例如“关闭”“打开应用”“复制验证码”；但“原样调用其他应用通知按钮”不属于该 API 的可靠能力。

2. **QWebEngine 不会自动让原生窗口适配网页内容高度和宽度。**

   Vue 内容变化后，需要前端通过 `ResizeObserver` 测量尺寸，再经 QWebChannel 调用 Python 方法，由 Python 修改 `QWindow/QWidget` 尺寸并重新定位。

3. **需要按钮时不能使用整窗鼠标穿透。**

   旧实现中的：

   ```python
   Qt.WindowTransparentForInput
   ```

   会让整个窗口不接收鼠标事件，适合纯展示胶囊，但不适合带“关闭”“操作”按钮的通知。

   新方案应使用“不抢焦点但可接收点击”的窗口标志，并尽量让每个原生窗口只包裹一张通知卡片，避免透明区域挡住桌面操作。

4. **开发环境能读取通知，不代表打包后的普通 exe 在所有用户机器上都稳定具备权限和清单能力。**

   微软文档要求应用清单包含 **User Notification Listener** 能力。完整 MSIX 可直接在清单设计器中勾选；PyInstaller/Nuitka 生成的普通 exe 默认没有包标识和清单能力。

   开发阶段可以先验证当前 Python 进程的授权流程；正式分发、开机自启、后台任务和稳定的系统权限入口，建议使用 **Sparse Package（稀疏 MSIX 包标识）+ External Location**，而不是把整个项目强行改成完整 MSIX。

5. **Python 3.14 的基础运行链路已验证，但打包链路仍需单独验证。**

   当前项目 `.venv` 为 Python `3.14.7`，已实际安装并运行 `PySide6 6.12.1`、`winrt-runtime 4.2.1` 和 `4!10.0.28000.3231` 系列 `winrt-Windows.*` 命名空间包，能够创建 WebEngine 窗口并读取通知。

   这并不等于 PyInstaller/Nuitka、QtWebEngineProcess 收集和 sparse package 注册已经验证。M5 打包阶段如果遇到新 Python 版本兼容问题，仍可临时回退到 Python 3.13 发布，但业务代码不应提前绑定 3.13 专属写法。

---

## 2. 推荐总体架构

### 2.1 进程内数据流

```text
Windows 通知中心
        │
        │ WinRT UserNotificationListener
        ▼
WinRTNotificationSource
        │ 原始通知 DTO / 权限状态
        ▼
NotificationService
        │ 去重、差异比较、合并、过滤
        │ Qt Signal（线程安全）
        ▼
ToastManager
        │ 替换/关闭 ToastWindow
        ▼
ToastWindow（全局唯一的顶部窗口，新通知替换旧通知）
        │ QWebChannel
        ▼
Vue 3 NotificationCard
        │ ResizeObserver 上报实际宽高
        ▼
Python 调整窗口尺寸和顶部位置
```

### 2.2 为什么 MVP 建议“一条通知一个原生窗口”

> M3-2 之后改为**全局只有一个窗口**：用户要求新通知出现时旧通知立刻消失、直接显示在同一个窗口里。原来“一条通知一个窗口 + 最多 3 条堆叠 + 等待队列”的方案已移除（`--max-visible` 参数随之删除）。下面保留的是 M0～M2 的原始取舍记录。

顶部通知通常同时只有 1～3 条。每条通知使用独立透明窗口有几个好处：

- 窗口矩形尽量紧贴单张卡片，卡片之间的大空隙不会拦截鼠标。
- 需要注意：M1 时期卡片外围为了显示外阴影保留过少量 padding，这部分属于原生窗口命中区域，不能假设 CSS 透明像素会自动穿透；现在阴影和 padding 已去掉，窗口命中区域就是卡片本身。
- 单条通知关闭、动画、自动消失不会影响其他窗口。
- 多显示器定位和屏幕热插拔处理更简单。
- 不需要把多个卡片的不规则可见区域同步成 Windows 窗口 Region。

代价是多条通知会创建多个 QWebEngineView。MVP 限制最多同时显示 3 条即可；后续如果内存占用明显，再改成“每块屏幕一个宿主窗口 + 动态 Region/掩码”或窗口池。

---

## 3. 技术依赖

### 3.1 Python 侧

当前 `pyproject.toml` 已使用 Python 3.14 和 PyWinRT 4.x：

```toml
requires-python = ">=3.14"

dependencies = [
    "pyside6>=6.12.1",
    "win11toast>=0.36.3",
    "winrt-runtime>=4.2.1",
    "winrt-windows-applicationmodel>=4!10.0.28000.3231",
    "winrt-windows-foundation>=4!10.0.28000.3231",
    "winrt-windows-foundation-collections>=4!10.0.28000.3231",
    "winrt-windows-ui-notifications>=4!10.0.28000.3231",
    "winrt-windows-ui-notifications-management>=4!10.0.28000.3231",
]
```

说明：

- `winrt-*` 每个命名空间对应独立 PyPI 包，不能只安装 `winrt-runtime` 后假设所有命名空间都可导入；缺少 `NotificationKinds` 时，需要补的是 `winrt-Windows.UI.Notifications`，而不是旧版 `winsdk` 或 `winrt` 总包。
- `win11toast` 只用于“发出”通知：启动自检（`startup_check.py`）和 `scripts/send_test_toast.py`；读取仍然只走 PyWinRT 的 `UserNotificationListener`，两者不要混用。
- M0/M1 尚未引入 `qasync`，因为 UI 侧只有 Qt 定时器和桥接信号。M2 接入轮询时，优先评估独立 `QThread` + 该线程内 asyncio 事件循环，再通过 Qt Signal 把通知 DTO 发回 UI 线程；如果实现成本过高，再引入 `qasync` 把 asyncio 接入 Qt 主循环。
- 读取应用图标流时，按实际 import 再补 `winrt-Windows.Storage.Streams`，不要提前加入未使用的大串依赖。

### 3.2 前端侧

- Vue 3 + Vite。
- 第一版不建议引入重型 UI 组件库。
- 动画优先使用 Vue `<TransitionGroup>` 和 CSS transition；如果需要弹性手势动画，再引入 `motion-v`。
- QWebChannel 使用 Qt 提供的 `qwebchannel.js`，建议复制到 `frontend/public/vendor/qwebchannel.js`，避免 Vite 构建时解析 `qrc://` 路径。

---

## 4. 推荐项目结构

当前项目采用扁平包布局，M0/M1 已落地的结构如下：

```text
Pyisland_toast/
├─ pyproject.toml
├─ uv.lock
├─ docs/
│  ├─ notification-island-technical-plan.md
│  └─ development-log.md
├─ scripts/
│  ├─ check_winrt_notifications.py
│  └─ send_test_toast.py
├─ pyisland_toast/
│  ├─ __init__.py
│  ├─ __main__.py
│  ├─ app.py
│  ├─ paths.py
│  ├─ bridge/
│  │  ├─ __init__.py
│  │  └─ toast_bridge.py
│  └─ windows/
│     ├─ __init__.py
│     ├─ native_win32.py
│     ├─ screen_utils.py
│     └─ toast_window.py
└─ frontend/
   ├─ package.json
   ├─ package-lock.json
   ├─ vite.config.js
   ├─ index.html
   ├─ public/
   │  └─ vendor/
   │     └─ qwebchannel.js
   └─ src/
      ├─ main.js
      ├─ App.vue
      ├─ bridge.js
      ├─ style.css
      ├─ components/NotificationCard.vue
      ├─ composables/useCardSize.js
      └─ styles/theme.css
```

M2 已落地的模块：

```text
pyisland_toast/
├─ notifications/
│  ├─ __init__.py
│  ├─ models.py          # AppInfo / NotificationItem / key / payload
│  ├─ dedupe.py          # diff_snapshots / NotificationTracker
│  ├─ source.py          # NotificationSource 协议与权限状态常量
│  ├─ winrt_source.py    # WinRTNotificationSource
│  ├─ fake_source.py     # FakeNotificationSource
│  └─ poller.py          # NotificationPollThread（QThread + asyncio）
└─ windows/
   └─ toast_manager.py   # 队列、堆叠、关闭补位
```

M3-1 已落地的模块：

```text
pyisland_toast/
├─ controller.py     # LiveController：监听状态机 + 权限探测线程 + 快照转换
├─ tray.py           # TrayController：托盘图标、菜单与状态文案
└─ startup_check.py  # StartupSelfCheck：启动自检通知的发送与读回确认
```

M3-2 已落地的模块：

```text
pyisland_toast/
├─ notify_policy.py              # NotifyPolicy：免打扰、按来源限流、临时静默
├─ icons.py                      # 图标文件查找与 Data URL（frontend/dist/img → frontend/public/img）
└─ windows/webengine_profile.py  # 应用级共享 QWebEngineProfile 与显式销毁
```

图标资源由用户提供，放在 `frontend/public/img/`（`PyislandLogo.png` / `PyislandLogo.ico`），构建后进入 `frontend/dist/img/`；托盘图标、启动自检通知图标和卡片默认图标都优先用它，找不到文件时才退回代码绘制，不再手绘占位。

M3-3 已落地的模块：

```text
pyisland_toast/
└─ config.py  # AppConfig、配置路径解析、读写与摘要
```

M3-4 / M3-5 已落地的模块：

```text
pyisland_toast/
├─ notifications/source.py        # 协议新增 remove_notification(native_id)
├─ notifications/winrt_source.py  # UserNotificationListener.remove_notification
├─ notifications/poller.py        # request_remove / removeFinished
└─ controller.py                  # request_remove / removeFinished 转发

frontend/src/
├─ components/NotificationCard.vue  # 单条卡片（时间戳 + 右侧两个按钮 + 上滑关闭）
├─ composables/useCardSize.js       # ResizeObserver + 尺寸上报
└─ styles/theme.css                 # 主题变量与进出场过渡
```

M3-6 已落地的模块：

```text
pyisland_toast/
├─ settings_controller.py         # SettingsController：立即生效 + 关闭窗口时写盘
├─ bridge/settings_bridge.py      # 设置页桥接（对象名 settingsBridge）
└─ windows/settings_window.py     # 设置窗口（QWebEngine + Vue）

frontend/src/
├─ settings/SettingsApp.vue       # 设置页：三行开关 + 显示屏幕 + 关闭
└─ settings/SwitchControl.vue     # 扁平开关
```

M3 后续按需要新增，而不是一次性创建空模块：

```text
pyisland_toast/
└─ logging_setup.py
```

当前 `pyproject.toml` 的 Hatch 包路径为 `pyisland_toast`，没有使用 `src/` 布局；后续若迁移到 `src/`，必须同步修改 `[tool.hatch.build.targets.wheel]`。

---

## 5. 通知数据模型与桥接协议

### 5.1 Python 内部模型

```python
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AppInfo:
    app_id: str
    name: str
    icon_data_url: str | None = None


@dataclass(frozen=True, slots=True)
class NotificationItem:
    native_id: int
    creation_time: str
    key: str
    app: AppInfo
    title: str
    body: str
    summary: str
    duration_ms: int = 5000
    sticky: bool = False
```

`key` 建议由以下字段组成：

```text
app_id + native_id + creation_time
```

只使用通知 ID 可能在应用复用 ID 或通知被删除后重新出现时产生误判；加入创建时间更稳。

### 5.2 Python 发给 Vue 的 JSON

桥接对象不要直接把 WinRT 对象传给 QWebChannel，而是序列化成普通 JSON：

```json
{
  "id": "toast-key",
  "appName": "微信",
  "title": "消息标题",
  "body": "消息正文",
  "icon": "data:image/png;base64,...",
  "timestamp": "14:30",
  "duration": 5000,
  "sticky": false,
  "canRemove": true,
  "actions": [
    { "id": "close", "label": "关闭" }
  ]
}
```

M1 已实现的桥接对象名为 `toastBridge`，接口如下：

```python
class ToastBridge(QObject):
    # Python -> JavaScript
    presentRequested = Signal(str)    # JSON 字符串：展示或更新通知
    dismissRequested = Signal()        # Python 要求前端播放退场动画

    # JavaScript -> Python 后再由 Python 内部转发的信号
    frontendReady = Signal()
    sizeChanged = Signal(float, float)
    userCloseRequested = Signal()
    closeFinishedRequested = Signal()
    userActionRequested = Signal(str, str)  # 卡片按钮：通知 id + 动作 id

    @Slot()
    def frontend_ready(self) -> None: ...

    @Slot(float, float)
    def report_size(self, width: float, height: float) -> None: ...

    @Slot()
    def user_close(self) -> None: ...

    @Slot()
    def close_finished(self) -> None: ...

    @Slot(str, str)
    def user_action(self, notification_id: str, action_id: str) -> None: ...
```

M2 起已提供带通知 ID 的动作接口 `user_action(notification_id: str, action_id: str)`（M3-2 就位）。M3-4 起 payload 增加 `canRemove`（真实通知为 `true`，本地告示为 `false`），前端据此决定是否显示“隐藏并从通知中心删除”按钮，动作 id 固定为 `remove`。不要让关闭按钮直接调用 WinRT 删除 API：“隐藏横幅”走 `user_close()`，“删除系统通知”走 `user_action(id, "remove")`，两者是两个明确动作。

### 5.3 Vue 上报尺寸

M1 没有把尺寸序列化成 JSON，而是通过 QWebChannel 直接传递两个数值：

```javascript
bridge.report_size(width, height)
```

尺寸取自最外层 `.stage` 的 `offsetWidth/offsetHeight`。阴影和外围 padding 已按用户要求去掉，所以这个尺寸就是卡片本身，原生窗口边框紧贴卡片。Python 侧会向上取整、限制最小尺寸和屏幕最大尺寸，再调用 `setFixedSize()` 并重新顶部居中。

M1 的关键尺寸为：

```text
stage padding：0（不再留阴影 padding）
卡片最大 CSS 宽度：560px
Python 原生窗口最大宽度：600px
卡片最小高度：54px
应用图标：34×34px
关闭按钮：24×24px
```

卡片不再有阴影和 `backdrop-filter` 模糊，背景改为接近不透明（浅色 0.97 / 深色 0.97），靠 1px 边框区分层次；进出场动画只做透明度变化，避免位移被窗口边缘裁掉。

---

## 6. WinRT 通知采集模块

### 6.1 第一阶段使用轮询，而不是先做后台任务

旧实现已经验证过一条稳定路径：

1. 调用 `RequestAccessAsync()` 申请权限。
2. 授权后调用 `GetNotificationsAsync(NotificationKinds.Toast)`。
3. 首次启动只建立基线，不把通知中心里的历史消息全部弹出来。
4. 每 1.5～2 秒拉取一次快照。
5. 通过 ID 和创建时间去重。
6. 权限撤销时停止并提示用户，而不是把空列表误认为“没有通知”。

第一版建议保留这个方案。`NotificationChanged` 事件可以作为第二阶段的低延迟优化：

- 事件触发后做一次 debounce，例如 200ms 内合并多次变化。
- 仍然调用 `GetNotificationsAsync()` 做最终差异同步。
- 轮询保留为兜底，防止个别机器事件不来或事件参数不完整。

### 6.2 通知文本解析

使用 `ToastGeneric` 绑定：

- 第一个文本元素作为标题。
- 后续文本元素用换行拼接为正文。
- 某些通知可能没有 `ToastGeneric` 绑定，需要降级为应用名或“收到一条新通知”。
- 单条通知解析失败不能影响其他通知。

核心 API（已在 PyWinRT 4.x 中验证）：

```python
from winrt.windows.ui.notifications import NotificationKinds
from winrt.windows.ui.notifications.management import (
    UserNotificationListener,
    UserNotificationListenerAccessStatus,
)

listener = UserNotificationListener.current
status = await listener.request_access_async()
notifications = await listener.get_notifications_async(NotificationKinds.TOAST)
```

实测注意：

- 普通 Python 进程可以没有 Windows 包身份，同时 `get_access_status()` 仍可能返回 `ALLOWED`；正式安装版的权限稳定性仍需通过 sparse package 验证。
- 部分系统通知读取 `app_info.display_info.display_name` 时可能抛出 `OSError(22, '尚未实现')`。迁移到正式 Source 时必须按单条通知捕获异常，不能让一条异常中断整轮快照。
- 2026-12-29 实测补充：由无包身份进程发出的通知（例如 `scripts/send_test_toast.py` 用 win11toast 发送的 Toast）连 `app_info` 本身都会抛 `OSError(22, '尚未实现')`，显式指定 PowerShell AUMID 也一样。这类通知只能显示“未知应用”和默认图标，去重键退化为 `unknown:<通知 ID>`；因此应用名与图标显示需要用真实应用的通知验证。
- 2026-12-29 补充：我们自己发的启动自检通知同样读不到应用信息，`startup_check.py` 会在快照进入窗口管理器之前按标题把它重新标成 `Pyisland Toast` 并补上自己的图标（`LiveController` 的 `snapshot_transform`）；其他应用发来的通知不做任何改写。
- `NotificationBinding.get_text_elements()` 返回的是文本节点集合；第一个节点通常是标题，后续节点可作为正文，但不能假设所有应用都遵守该顺序。

### 6.3 应用图标

通过 `AppInfo.DisplayInfo` 获取：

- `display_name`
- `get_logo(size)` 返回的图片流

建议在内存中转换为 PNG Data URL，并按 `app_id + logo 尺寸` 缓存。第一版不建议把通知正文、联系人、验证码等写入本地数据库或日志。

### 6.4 通知删除语义要分开

需要区分三种行为：

1. **仅隐藏我们的顶部横幅**：不调用系统删除 API，Windows 通知中心仍保留该通知。
2. **删除系统通知**：调用 `RemoveNotification(native_id)`，通知中心中的对应记录也会消失。
3. **清空全部通知**：`ClearNotifications()` 风险很大，会删除其他应用的所有通知，不建议放在普通按钮上。

M3-4 已落地前两种：卡片右侧并排两个按钮，× 只隐藏横幅，🗑 先隐藏横幅再请求删除系统通知。删除请求经 `ToastManager.removeRequested(key, native_id)` → `LiveController.request_remove(native_id)` → `NotificationPollThread.request_remove()`（`asyncio.run_coroutine_threadsafe` 投递到线程内事件循环）→ 通知源 `remove_notification(native_id)`，结果由 `removeFinished(native_id, ok)` 回到 UI 线程；删除失败只记日志，不重新弹窗。第三种仍然不做。

---

## 7. 顶部窗口、自适应宽度和定位

### 7.1 窗口标志

需要按钮时，参考组合：

```python
self.setWindowFlags(
    Qt.FramelessWindowHint
    | Qt.WindowStaysOnTopHint
    | Qt.Tool
    | Qt.WindowDoesNotAcceptFocus
)
self.setAttribute(Qt.WA_TranslucentBackground, True)
self.setAttribute(Qt.WA_NoSystemBackground, True)
self.setAttribute(Qt.WA_ShowWithoutActivating, True)
```

Windows 下还可以通过 ctypes 补充扩展样式，例如 `WS_EX_NOACTIVATE`，进一步避免显示通知时抢走当前窗口焦点。但不要默认加 `WS_EX_TRANSPARENT`，否则卡片按钮无法点击。

鼠标命中测试需要特别区分：

- `WS_EX_NOACTIVATE` 只表示不抢激活和焦点，不代表鼠标点击会穿透到下层窗口。
- `Qt.WindowTransparentForInput`、顶层 `WA_TransparentForMouseEvents` 或 `WS_EX_TRANSPARENT` 会让整个窗口/控件子树不接收鼠标事件，关闭按钮也会失效。
- Win32 分层窗口在特定绘制路径下支持按 color-key 或 alpha=0 区域穿透，但 Qt + QWebEngine/Chromium 的合成结果不能简单等同于“CSS 透明区域自动穿透”。
- 阴影 padding 已去掉：卡片外围没有透明区域，窗口命中区域就是卡片本身。

### 7.2 宽度自适应闭环

不能只靠 CSS `width: auto`，因为 QWebEngineView 的原生窗口尺寸不会自动跟随网页。

推荐流程：

1. Python 先给窗口一个安全初始宽度，例如 `380px`，高度可先给 `0` 或隐藏。
2. Vue 卡片使用：

   ```css
   .toast-card {
     width: fit-content;
     max-width: min(420px, calc(100vw - 32px));
   }
   ```

3. `ResizeObserver` 监听最外层容器，在 `requestAnimationFrame` 或 30ms debounce 后上报 `width/height`。
4. Python 对尺寸做整数化、上下限钳制和 1px 死区判断。
5. Python 修改窗口尺寸，并保持窗口顶部中心点不变：

   ```python
   x = screen_geo.x() + (screen_geo.width() - new_width) // 2
   y = current_top_y
   self.animate_geometry(x, y, new_width, new_height)
   ```

6. 首次收到正确尺寸前保持透明或 `hide()`，避免用户看到错误尺寸的白色方块或明显跳变。

宽度限制建议：

```text
最小有效上报尺寸：80×40px（小于该值时不收缩原生窗口）
Python 最大窗口宽度：600px
前端卡片最大宽度：560px
屏幕左右安全边距：12px
顶部边距：40px（`ToastWindow.TOP_MARGIN`，留出位置避免压住浏览器、IDE 等软件的工具栏）
短文本：按内容收缩
长文本：M1 先单行省略；M2 再根据通知类型决定是否允许正文换行到 2～3 行
```

M1 为了实现“紧凑长条”，标题和正文都使用单行省略，并通过卡片 `title` 属性保留完整文本提示。后续如果要显示验证码或多行消息，应增加可展开状态，而不是默认把所有通知撑成高卡片。

旧项目里的跑马灯适合极短胶囊，但通知中心通常有标题和正文，第一版不建议一上来做跑马灯。

### 7.3 单窗口替换（M3-2 起）

`ToastManager` 只维护一个 `ToastWindow` 实例和当前显示的那条通知：

- 窗口实例只创建一次，之后一直复用（包括被关闭之后）。
- 新通知到达时直接 `present()` 替换内容，旧通知立刻消失：不播放离场动画，也不另开窗口往下排。
- 没有等待队列：同一轮快照里到达多条时，只有最后一条会留在屏幕上。
- 告示（弹窗次数过多）不占用这个窗口：它用 `anchor="top-right"` 另开一个右上角窗口（见 7.5），所以告示等待用户选择期间，通知窗口照常显示新通知，不再丢弃。
- 关闭和自动消失只隐藏窗口，不销毁实例；退出时由 `ToastManager.shutdown()` 立即销毁两个窗口，再释放共享 profile。

因此 `ToastManager` 不再维护可见列表、等待队列和堆叠偏移，`--max-visible` 参数已删除。

### 7.5 告示窗口：右上角独立窗口（M3-2 补充）

限流告示和通知卡片共用同一个 `ToastWindow` 类，只是锚点不同：

- `screen_utils.top_right_rect()`：按可用区域右上角计算矩形，距右边 `SCREEN_SIDE_MARGIN`（12px）、距顶部 `TOP_MARGIN`。
- `ToastWindow(anchor="top-right")`：位置走右上角；`anchor="top"`（默认）仍是顶部居中。
- `ToastManager` 维护两个窗口实例：通知窗口（`_window`）和告示窗口（`_prompt_window`），各自复用、各自独立关闭；`shutdown()` 两个都销毁。
- 告示 payload 额外带 `prompt: true` 和 `maxWidth: 340`：前端据此把卡片收窄，并允许标题、正文换行（`.card--prompt`），避免右上角窗口过宽压到顶部中间的通知。
- 同一个来源重复触发时告示原地更新；不同来源触发时换成最新的一条告示（旧告示发 `dismissed`）。

### 7.4 自动消失时间

根据内容长度动态计算，例如：

```text
基础时间：4 秒
每增加一定字数增加时间
最大：9～10 秒
错误、验证码、通话类：可设置为 sticky，需手动关闭
```

Windows 本身通常已经播放通知声音，不建议应用再重复播放提示音。

---

## 8. 多显示器与高 DPI

### 8.1 屏幕选择策略

第一版可提供配置项：

- `primary`：始终在主屏幕顶部居中。
- `cursor`：跟随鼠标当前所在屏幕。
- `foreground_window`：跟随当前前台窗口所在屏幕。

建议默认 `cursor` 或 `primary`。如果选择前台窗口，需要通过 Win32 `GetForegroundWindow()`、`GetWindowRect()` 判断屏幕。

### 8.2 使用 availableGeometry

使用：

```python
screen.availableGeometry()
```

而不是 `screen.geometry()`，这样任务栏在顶部时不会被遮挡。若用户把任务栏放到顶部，通知应出现在任务栏下方。

### 8.3 屏幕变化监听

监听 `QGuiApplication` 的信号：

- `screenAdded`
- `screenRemoved`
- `primaryScreenChanged`

监听每个 `QScreen` 的：

- `geometryChanged`
- `availableGeometryChanged`
- `logicalDotsPerInchChanged`

发生分辨率变化、缩放变化、显示器断开或任务栏位置变化时，重新计算所有可见窗口位置。

### 8.4 DPI 注意事项

- Qt 6 默认启用高 DPI 缩放，窗口坐标和 `move()/resize()` 使用逻辑像素，不要手动乘 `devicePixelRatio`。
- 只有调用 Win32 原生像素 API、处理 HICON 或截图时才需要考虑物理像素。
- 不要在 QApplication 创建后再手动设置进程 DPI Aware；如确需设置，必须在创建 QApplication 前完成。
- 测试缩放比例至少覆盖 100%、125%、150%，以及不同屏幕不同缩放比例。

---

## 9. Vue 前端实现要点

### 9.1 QWebChannel 初始化

在 `index.html` 中引入：

```html
<script src="./vendor/qwebchannel.js"></script>
```

`bridge.js` 负责：

- 等待 `QWebChannel` 和 `qt.webChannelTransport`。
- 获取 `toastBridge`。
- 注册 Python 信号监听。
- 浏览器普通预览时进入 mock 模式，方便不启动 Python 也能调样式。

### 9.2 组件边界

M1 为了快速验证闭环，卡片模板、主题变量和尺寸上报都放在 `App.vue` 中。M3-5 已完成拆分：`App.vue` 只保留桥接、当前通知状态、关闭计时和 payload 规范化，`bridge.js` 只负责 QWebChannel 连接：

- `components/NotificationCard.vue`：单条卡片。
- `composables/useCardSize.js`：ResizeObserver 和尺寸上报。
- `styles/theme.css`：颜色、圆角、浅色/深色变量（阴影已移除）。

暂时不需要复杂的前端状态管理库。每个原生窗口只展示一条通知，Vue 内部只维护当前卡片和退场状态。

M3-5 同时在标题行右侧显示通知到达时间（`HH:MM`；告示卡片不显示，隐私模式仍显示），并把卡片右侧按钮改成并排两个（× 仅隐藏、🗑 隐藏并删除系统通知）。浏览器预览时在地址后加 `?prompt=1` 可以预览告示卡片。

当前深浅色通过 `@media (prefers-color-scheme: dark)` 跟随系统。若实测 Windows 切换主题后 WebEngine 不实时响应，再由 Python 监听 `QGuiApplication.styleHints().colorScheme()`，通过信号或 `runJavaScript()` 给 `document.body` 设置 `data-theme`。

### 9.3 安全渲染

- 标题和正文使用 Vue 文本插值 `{{ }}`，不要使用 `v-html`。
- 不直接执行通知 XML 中的脚本或远程内容。
- 图标只接受我们转换后的 Data URL 或受控本地资源。
- 外链点击交给 Python 校验后通过系统浏览器打开。

### 9.4 开发与生产加载

开发模式：

```text
uv run python -m pyisland_toast --dev
# 并在另一个终端执行：npm --prefix frontend run dev
```

Vite 地址固定为 `http://127.0.0.1:5173/`。

生产模式：

```text
npm --prefix frontend run build
uv run python -m pyisland_toast
```

通过 `QUrl.fromLocalFile()` 加载 `frontend/dist/index.html`。Vite 已配置 `base: './'`，避免 `file://` 下静态资源路径错误。修改前端后必须重新构建，除非使用 `--dev`。

调试原生窗口边界时使用：

```text
uv run python -m pyisland_toast --debug-bounds
```

该参数会给前端 URL 增加 `debugBounds=1`，普通启动不显示红框。

### 9.5 上滑关闭（M3-7 已落地）

口径（用户拍板）：在卡片上按住鼠标向上滑动即可关闭，不用点右侧的 ×；指针放在窗口上向上滚滚轮同样关闭；普通通知卡片和右上角的告示卡片同理。

- 实现位置：`components/NotificationCard.vue`，只改前端，不动后端——滑动关闭仍然发原来的 `close` 事件（`user_close` → 窗口隐藏），语义和点 × 完全一致：只隐藏横幅，不删除系统通知；告示卡片关闭后 60 秒冷却照旧。
- 手感：`pointerdown` 记下起点，`pointermove` 只认向上位移（向下拖不动），实时给卡片加 `translateY(-距离)` 并按距离降低不透明度（最低 0.4），同时加 `card--dragging`（`cursor: grabbing` + 禁用文字选中）。
- 阈值：卡片高度的 35%，钳制在 24~72 像素；小于 3 像素的抖动不算拖动。没过阈值松手用 Web Animations API 回弹，过阈值则先滑出窗口上沿（120ms）再发 `close`。
- 滚轮关闭：监听 `window` 的 `wheel`（`passive: false`），指针只要在窗口范围内（包括按钮上）向上滚，就把位移累加到同一个阈值，超过就关闭；向下滚可以把位移减回去，停止滚动 220ms 后回弹。鼠标滚轮一格约 100 像素，所以一格就能过阈值；捏合缩放（`ctrlKey`）不参与，避免误关。
- 不抢点击：在按钮、链接等可点元素上按下不启动拖动，所以 ×、🗑 和告示的“5分钟 / 半小时 / 一小时”照常可点。
- 安全性：拖动期间来了新通知（`item` 变化）会放弃拖动并清掉动画；滑出动画期间被新通知顶掉时不再发 `close`，避免把新通知关掉；组件卸载时移除 window 级监听。
- 已知限制：卡片紧贴窗口边框，上滑时会被窗口上沿裁掉（看起来是从上沿滑出去），窗口本身不跟着移动；前端没有自动化测试，只做了真实窗口 + 合成指针事件的验证。

---

## 10. 托盘、设置和免打扰

第一版最小托盘已在 M3-1 落地（`tray.py` + `controller.py`）：

- 暂停/继续通知监听（暂停后停止轮询线程，恢复时重置去重基线，避免补弹暂停期间的历史通知）。
- 立即检查权限状态（`LiveController.check_access_async()` 在后台线程查询，结果通过信号回传）。
- 打开 Windows 通知设置（`ms-settings:notifications`）。
- 退出应用并清理 asyncio 任务、WebEngine 进程和托盘图标。
- 菜单第一项实时显示状态文案：`正在监听通知` / `已暂停监听` / `未获得通知读取权限（<状态>）` / `监听出错：<详情>` / `已停止`。
- 托盘图标优先使用 `frontend/public/img/PyislandLogo.*`（查找逻辑在 `icons.py`），找不到文件时才退回代码绘制；`--no-tray` 可关闭托盘，检查模式（`--check`）默认不显示托盘。

### 10.1 免打扰与同来源刷屏拦截（M3-2 已落地）

口径由用户拍板：**托盘手动开关 + 同来源刷屏自动打断**，不做全屏自动静默（全屏静默仍留在 M5）。

- 托盘新增可勾选的“免打扰”项（`TrayController.doNotDisturbToggled` / `set_do_not_disturb`）。开启后 `NotifyPolicy` 对所有新通知返回 `quiet`：轮询和去重照常进行，只是不弹横幅；托盘提示会显示“免打扰已开启”。
- 免打扰和静默期间到达的通知**不会补弹**：它们已经进入去重基线，关掉开关后只展示之后新出现的通知。
- 限流：`notify_policy.py` 按来源分组（`source_key()` 优先应用名，因为无包身份通知的 `app_id` 每条都不同），默认 **10 秒内 5 条** 触发；已有通知的内容更新（`count=False`）不计入，避免进度类通知的频繁更新被误判成刷屏。
- 触发后：丢弃该条通知，并在**右上角另开一个窗口**弹出 sticky 告示（通知窗口保留上一条，不受影响）——
  - 标题：`检测到<来源>弹窗次数过多`
  - 正文：`是否要设为短时间不弹出？`
  - 按钮：`5分钟` / `半小时` / `一小时`（动作 id 为 `mute:5` / `mute:30` / `mute:60`）
- 告示不挡通知：告示有自己的窗口（见 7.5），等待用户选择期间通知窗口照常显示新通知，不再因为“告示优先”而丢弃。
- 触发限流的那个来源仍受策略约束：告示弹出后进入 **60 秒冷却**（latch），冷却内该来源的通知不再弹横幅（这是刷屏拦截本身，不是告示遮挡）；其他来源不受影响。
- 按钮点击链路：Vue `handleAction` → `ToastBridge.user_action(id, action_id)` → `ToastWindow.actionTriggered` → `ToastManager._on_action` → `NotifyPolicy.mute_source(key, minutes)`；非 `mute:` 动作只转发 `actionTriggered` 信号，不改策略。
- 阈值、窗口和冷却的默认值仍是常量（`DEFAULT_BURST_THRESHOLD` / `DEFAULT_BURST_WINDOW_S` / `DEFAULT_BURST_COOLDOWN_S`），M3-3 起可以由配置文件覆盖（见 10.2）。

### 10.2 本地 JSON 配置（M3-3 已落地）

配置文件默认在 `%APPDATA%\PyislandToast\config.json`（`config.py` 的 `config_path()`；环境变量 `PYISLAND_TOAST_CONFIG` 可覆盖路径，调试和测试用）。首次启动时文件不存在会写一份默认配置。

```json
{
  "enabled": true,
  "displayScreen": "cursor",
  "privacyMode": false,
  "ignoreApps": [],
  "doNotDisturb": false,
  "burst": { "threshold": 5, "windowSeconds": 10.0, "cooldownSeconds": 60.0 },
  "mutedSources": {}
}
```

口径（用户拍板）：

- 位置：用户目录；范围：四项基础配置 + 免打扰 + 临时静默；生效方式：托盘“重新加载配置”；隐私模式：只显示提示语。
- `enabled`：总开关，关掉后不弹任何横幅，轮询和去重照常进行。
- `displayScreen`：`cursor` / `primary`；命令行 `--screen` 优先于配置。
- `privacyMode`：卡片标题固定为“收到一条新通知”，不显示应用名、原标题和正文；告示标题也改成不带来源名的“检测到弹窗次数过多”。只影响之后展示的通知，已经显示的卡片不会改写。
- `ignoreApps`：按应用名匹配（同时兼容 app_id），不区分大小写；命中的通知不弹，也不计入限流次数。
- `doNotDisturb`：免打扰开关，重启后保留；托盘勾选会写回文件。
- `burst`：限流阈值、时间窗和冷却秒数；`NotifyPolicy.set_burst_limits()` 支持运行时修改。
- `mutedSources`：`来源名 -> 到期时刻（Unix 秒）`；读取时丢弃已过期和格式不对的项，告示按钮产生的静默会写回文件，重启后未到期的继续生效。
- 校验：类型不对的字段回退到默认值并记录警告；阈值最小 2，时间窗和冷却最小 0.1 秒。
- 写盘：先写 `.tmp` 再替换；应用配置期间不重复写（`restore_mutes(..., emit=False)`）。
- 隐私保护：日志只打印配置路径和开关摘要，不记录通知正文。

仍然留给后续的可选增强：

- 全屏应用或游戏时自动静默。
- 演示模式/专注模式。
- 电池供电时减少动画和 WebEngine 刷新。
- 按应用过滤、合并和设置停留时长。
- 托盘里的“解除静默”入口，以及忽略应用的选择界面（目前靠手改 JSON）。

### 10.3 设置窗口（M3-6 已落地）

口径（用户拍板）：形态用 Vue 页面（QWebEngine + 复用 `theme.css`），第一版只含基础开关，改动立即生效、关闭窗口时一次性写盘。

- 入口：托盘菜单“设置…”（`tray.settingsRequested`）；调试可用 `--settings` 启动后直接打开。
- 页面：同一个 `index.html` 用 `?view=settings` 切到设置页，`main.js` 静态引入两个根组件按 query 分支，避免 `file://` 下动态 import 的风险；设置页给 `html` / `body` 加 `settings-view` 类，覆盖通知页“内容宽度 + 透明底”的全局样式。
- 桥接：`bridge/settings_bridge.py` 的 `SettingsBridge`（对象名 `settingsBridge`）：slot `frontend_ready` / `set_enabled(bool)` / `set_do_not_disturb(bool)` / `set_privacy_mode(bool)` / `set_display_screen(str)` / `request_close()`；信号 `configLoaded(str)` 回传当前配置 JSON，字段名和 `config.json` 一致。
- 业务：`settings_controller.py` 的 `SettingsController.apply()` 立刻调用 `policy.set_enabled()` / `policy.set_do_not_disturb()` / `manager.set_privacy_mode()` / `manager.set_screen_mode()`（并同步 `screen_state`），同时把内存 `AppConfig` 改成新值；应用期间 `deferring` 为真，`app.py` 的 `persist()` 会跳过写盘，窗口关闭（`closed`）或退出（`aboutToQuit`）时由 `flush()` 一次性写回。非法屏幕来源和未知设置项直接忽略。
- 窗口：`windows/settings_window.py` 的 `SettingsWindow` 是普通带框窗口（标题“Pyisland Toast 设置”，默认 460×440），page 用 `shared_profile()`；实例只创建一次，关闭后隐藏、再次打开复用；`open()` 居中并重新推送配置，`shutdown()` 用 `destroy_object()` 在 `release_profile()` 之前销毁。
- 范围之外（保持后续）：托盘里的“解除静默”入口、忽略应用选择界面、限流参数编辑、可选动作（打开来源应用、复制验证码）。
- 隐私：设置窗口只显示配置项，不显示任何通知内容；隐私模式仍只影响之后展示的通知。

---

## 11. 打包与稀疏包身份

### 11.1 普通打包

PyInstaller/Nuitka 需要确保收集：

- `PySide6/QtWebEngineProcess.exe`
- Qt WebEngine 资源包、locales、GPU 相关 DLL。
- `qwebchannel.js` 和 `frontend/dist`。
- `winrt.windows.*` 子模块。
- 应用图标和托盘资源。

旧项目 `packaging/build.ps1` 中已经有部分 hidden import 和排除规则，可以从 Git 历史中恢复参考，但不要直接假设路径仍适用于新项目结构。

### 11.2 正式分发建议：Sparse Package

普通 exe 没有包标识。若要让通知监听权限、开机启动、后台任务、系统设置页跳转等能力更稳定，建议增加一个只包含清单和图标的稀疏 MSIX：

1. 创建 `AppxManifest.xml`，声明 `userNotificationListener` 能力。
2. 使用代码签名证书生成身份包。
3. 安装时通过 External Location 关联真实 exe 目录：

   ```powershell
   Add-AppxPackage `
     -Path "PyislandToast.Identity.msix" `
     -ExternalLocation "C:\Program Files\PyislandToast"
   ```

4. 卸载前先 `Remove-AppxPackage`。
5. 安装程序按当前用户注册，避免不同用户之间包状态混乱。

开发阶段可使用调试身份或直接运行 Python 进程验证；正式安装版再补齐签名和 sparse package。

### 11.3 后台监听的限制

如果程序完全退出，普通桌面进程不能继续弹通知。要实现“退出主窗口后仍在后台运行”，第一版应采用托盘常驻。

Windows 后台任务 + Python COM 服务器的打包和注册复杂度较高，不建议放在第一个可用版本中。若后续确实需要无窗口后台唤醒，可评估增加一个很小的 C# 通知助手，由它负责 WinRT 后台任务和系统集成，Python/Qt 负责界面。

---

## 12. 测试计划

### 12.1 不依赖真实 Windows 通知的单元测试

- ToastGeneric 文本解析：空绑定、只有标题、多段正文、异常文本节点。
- 通知去重：首次基线、新增、重复快照、删除后重建。
- 尺寸钳制：超长文本、空文本、极小宽度、屏幕宽度不足。
- 多屏定位：主屏、副屏、负坐标、任务栏在顶部、屏幕缩放变化。
- 单窗口规则：新通知顶掉旧通知、同 key 原地更新、关闭后窗口复用。
- 告示窗口：告示走右上角独立窗口、告示期间通知不丢弃、两个窗口独立关闭、退出时两个窗口都被销毁。

### 12.2 集成测试

用 `FakeNotificationSource` 替代 WinRT：

1. 启动后只建立基线。
2. 注入一条新通知，验证桥接 JSON。
3. Vue 上报尺寸后，验证窗口 geometry。
4. 注入删除事件，验证退场动画和窗口回收。
5. 模拟权限撤销，验证托盘状态和错误提示。

### 12.3 真机手工矩阵

- Windows 10 与 Windows 11。
- 1080p、2K、4K。
- 100%、125%、150% 缩放。
- 单屏、双屏、不同缩放比例、屏幕上下/左右排列。
- 任务栏位于底部、顶部、左侧。
- 全屏视频、全屏游戏、锁屏、远程桌面。
- 微信、QQ、邮件、系统通知等不同 Toast 模板。
- 通知中心权限允许、拒绝、撤销、重新授权。
- 本轮（M3-4 / M3-5）未覆盖该矩阵，只做了单屏 1920×1200、125% 缩放下的删除链路与卡片按钮实测。

---

## 13. 分阶段开发里程碑

### M0：项目骨架与顶部空窗口（已完成）

目标：先验证最关键的窗口形态。

- 使用 Python 3.14.7 和 PySide6 6.12.1 重建项目环境。
- 初始化最小 PySide6 应用。
- 创建无边框、透明、置顶、不抢焦点的顶部窗口。
- 支持主屏和鼠标所在屏顶部居中。
- 接入屏幕可用区域、分辨率和 DPI 变化后的重新定位。

实际验收：

- `--check` 可输出屏幕可用区域和窗口几何信息。
- 窗口使用 `availableGeometry()`，逻辑像素坐标不手动乘 DPR。
- Win32 扩展样式补充为 `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`。
- 多显示器不同缩放比例的长期真机矩阵仍需在 M2/M3 继续覆盖。

### M1：Vue 卡片与尺寸自适应（已完成）

目标：打通 QWebChannel 和尺寸闭环。

- 初始化 Vite + Vue3 工程。
- 完成左侧图标、标题、正文和关闭按钮的紧凑卡片。
- 引入 `qwebchannel.js`，桥接对象名为 `toastBridge`。
- Vue 通过 `ResizeObserver` 和 `requestAnimationFrame` 上报尺寸。
- Python 根据内容整数化、钳制尺寸并保持顶部居中。
- 支持用户关闭、Python 超时关闭、前端离场动画和安全销毁定时器。
- 支持浅色/深色 CSS 变量和 `--debug-bounds` 调试边框。

实际验收：

- `npm run build` 通过，Python 编译检查通过。
- 短文本窗口收缩，长文本在最大宽度内单行省略。
- 标题在上、正文在下，均左对齐。
- 调试红框可观察原生窗口边界；阴影 padding 现已去掉（见 7.2）。
- 关闭按钮可点击；当前未开启整窗鼠标穿透。
- 注意：M1 时期卡片外围的阴影 padding 会参与原生窗口命中；现已去掉，窗口边框紧贴卡片。

### M2：WinRT 通知服务、队列与多窗口堆叠（已完成）

目标：从单条 Demo 变成可连续显示真实通知的管理器。

通知采集部分：

- 新增 `notifications/models.py`，定义 `AppInfo`、`NotificationItem` 和稳定 key。
- 把诊断脚本中的权限检查、ToastGeneric 文本解析、包身份检查和单条异常隔离迁移到 `WinRTNotificationSource`。
- 使用独立 QThread + asyncio 循环或受控轮询任务获取快照，通过 Qt Signal 回到 UI 线程。
- 首次启动只建立基线，不批量弹出历史通知。
- 使用 `native_id + creation_time + app_id` 去重；处理通知删除后同 ID 重建。
- 权限拒绝或撤销时进入明确的错误/暂停状态，不能把空列表误判为没有通知。
- 应用图标先支持内存缓存和 Data URL；读取失败时使用当前默认图标。

窗口管理部分：

- 新增 `ToastManager`，维护可见窗口、等待队列、纵向偏移和关闭补位。
- 最多同时显示 3 条，其余进入队列；M2 不追求复杂弹性手势。
- 支持自动消失、手动关闭、同应用同内容合并或更新。
- 一条通知对应一个 `ToastWindow`，关闭动画结束后销毁窗口。
- 支持 `cursor` / `primary` 屏幕策略，并在屏幕分辨率、可用区域或热插拔变化后重排。
- 明确“仅隐藏横幅”和“删除系统通知”两种行为，M2 可先只做前者。

验收标准：

- 收到新 Toast 后顶部显示对应卡片。
- 启动时不批量弹出旧通知。
- 同一通知不会因轮询重复弹出。
- 连续多条通知不会重叠，关闭一条后其余窗口能平滑补位。
- 拒绝或撤销权限时有明确日志和后续托盘提示入口。

实际验收：

- `tests/` 下 69 项 `unittest` 全部通过，覆盖模型、去重、WinRT 解析、假源、轮询线程和 ToastManager。
- 真实源只读验证：权限 `ALLOWED`，10 条通知全部解析成功、0 条跳过，部分应用读到图标，其余使用默认图标。
- 真实源 + 轮询线程无界面验证：1 秒间隔拿到 4 次快照，线程可干净停止。
- 假源全链路（真实 WebEngine 窗口）：基线不弹历史通知，3 条显示 + 2 条排队，关闭后补位并全部自动消失。
- 真机端到端：用 `scripts/send_test_toast.py` 发送 3 条真实通知，同时运行应用，屏幕顶部可正常连续显示三条横幅。
- 权限撤销后轮询会停止，恢复入口由 M3 托盘提供；win11toast 发出的通知读不到应用信息，详见 6.2 的实测补充。
- 后续变更：M3-2 起展示方式改为单窗口替换，队列、堆叠和关闭补位已移除（见 7.3 与“M3-2 补充”）。

### M3：托盘、设置和系统操作

M3-1 已完成（最小托盘与监听控制器）：

- `controller.py`：`LiveController` 状态机（`starting` / `listening` / `paused` / `denied` / `error` / `stopped`），`statusChanged`、`accessChecked`、`snapshotReceived` 信号，`start` / `pause` / `resume` / `stop` / `check_access_async`，以及可选的 `snapshot_transform`（快照交给窗口管理器之前的改写钩子，转换失败时回退到原始快照）。
- `tray.py`：`TrayController` 托盘菜单（状态、暂停/继续、检查权限、打开通知设置、退出），`pauseRequested` / `resumeRequested` / `checkAccessRequested` / `openSettingsRequested` / `quitRequested` 信号。
- `startup_check.py`：`StartupSelfCheck` 启动自检。真实源在通知基线建立后用 win11toast 发一条“Pytoast正在运行”（正文带 4 位自检码），发送前先清掉同分组里上一次运行留下的启动通知；随后在快照里确认能读回本次通知，读回即 `passed`，发送失败或 15 秒超时即 `failed`，结果打印到控制台并用托盘气泡提示。自己的启动通知会被重新标成 `Pyisland Toast` 并补上自己的图标。
- `app.py` 改为通过 `LiveController` 驱动监听，`--no-tray` 可关闭托盘，`--no-startup-toast` 可关闭启动自检（假源和 demo 源本来就不发），检查模式默认不显示托盘。
- 新增 `tests/test_controller.py`（17 项）与 `tests/test_startup_check.py`（20 项）：控制器状态流转、权限拒绝、幂等启动、快照转换与回退、托盘文案与菜单信号、自检发送/读回/超时/失败降级；全套 106 项通过。
- 真机验证：`--source winrt` 启动后依次输出 `已发送启动通知 app_id=Python`、`通过：已读回启动通知 pyisland.toast.startup|<通知 ID>|<创建时间>`，并在屏幕顶部弹出该横幅后自动消失。

M3-2 已完成（免打扰、同来源刷屏拦截与真实图标）：

- `notify_policy.py`：`NotifyPolicy` 统一决定一条通知要不要弹横幅，返回 `show` / `quiet` / `muted` / `burst`；含免打扰开关、按来源限流（默认 5 条/10 秒）、打断后 60 秒冷却、`mute_source` / `unmute_source` / `reset`，以及 `doNotDisturbChanged` / `burstDetected` / `muteChanged` 信号和 `MUTE_CHOICES`。
- `icons.py`：`icon_path()` 依次在 `frontend/dist/img`、`frontend/public/img`、`img` 下找 `PyislandLogo.png` / `PyislandLogo.ico`，`icon_data_url()` 转成 Data URL；托盘、启动自检和卡片默认图标都优先用它。
- `windows/toast_manager.py`：新增 `policy` 参数、`actionTriggered(key, action_id)` 信号和 `show_prompt()`（sticky 告示）；新增通知走 `count=True`，内容更新走 `count=False`；被拦下的通知丢弃（当时的实现还会清掉队列里同来源的排队项，队列已在 M3-2 补充中移除）；告示按钮点击会调用 `policy.mute_source()`。
- `tray.py` / `app.py` / 桥接 / 前端：托盘加可勾选“免打扰”并同步 tooltip；`app.py` 创建策略并与托盘双向接线，打印 `[policy]` / `[action]` 事件；`ToastBridge` 新增 `userActionRequested` 与 `user_action` slot；`App.vue` 解析并渲染 payload 里的 `actions`，点击后回调桥接再走关闭流程。
- `notifications/models.py`：`NotificationItem` 新增 `actions` 字段，`to_payload()` 优先使用自定义按钮，为空时仍回退到默认“关闭”。
- 测试：新增 `tests/test_notify_policy.py`、`tests/test_icons.py`，`tests/test_toast_manager.py` 增加策略集成测试，`tests/test_controller.py` 增加托盘免打扰测试；全套 150 项通过。
- 真机验证：`--source winrt --check` 期间用 `scripts/send_test_toast.py --count 8 --delay 0.3` 连发 8 条，日志依次出现 `shown` ×3、`queued`、`[policy] 检测到 未知应用 弹窗次数过多（5 条），已打断并弹出告示`、`shown=prompt:未知应用`；点击“一小时”后输出 `[action] prompt:未知应用 -> mute:60` 与 `[policy] 未知应用 已设为短时间不弹出`，告示随即关闭。

M3-2 补充（单窗口替换与共享 WebEngine profile）：

- 展示方式改为全局单窗口：新通知直接替换同一窗口里的内容，旧通知立刻消失；等待队列、堆叠偏移、关闭补位和 `--max-visible` 全部移除（见 7.3）。
- 新增 `windows/webengine_profile.py`：应用级共享的 off-the-record profile（`NoPersistentCookies` + `NoCache`），窗口只创建 page；提供 `destroy_object()`（用 `shiboken6.delete` 立即销毁）和 `release_profile()`。
- 修复 Qt WebEngine 警告 `Release of profile requested but WebEnginePage still not deleted`：以前每个窗口各建一个 profile，窗口销毁时 profile 先于 page 被删，每关一个窗口就打一条；现在退出时先 `ToastManager.shutdown()` 立即销毁窗口（连带 page），再在 `main()` 的 `finally` 里释放 profile。
- `ToastWindow.present()` 复用窗口时重置 `_closed_emitted`；`_on_close_finished()` 只在 `_closing` 为真时关闭，避免迟到的离场回调把刚替换上来的新通知关掉；前端 `handlePresent()` 先 `clearCloseTimer()` 取消上一条遗留的关闭回调。
- 告示优先（**已在下一条补充中改掉**）：当时告示和通知共用一个窗口，告示还在等用户选择时普通通知直接丢弃。
- 验证：`compileall` 通过；`unittest` 150 项通过；真机连发 8 条，日志为 `shown` → `dismissed` → `shown` …（`visible` 始终不超过 1），告示照常弹出并可点击静默，stderr 不再出现 profile 警告。

M3-2 补充二（告示改到右上角独立窗口）：

- 用户反馈告示挡住通知、还会导致通知被丢弃，于是告示不再占用通知窗口，改成右上角独立窗口（见 7.5）。
- `screen_utils.top_right_rect()` 新增右上角几何；`ToastWindow` 新增 `anchor` 参数（`top` / `top-right`）；`ToastManager` 新增 `prompt_window_factory` 与告示状态（`prompt_key` / `prompt_visible` / `has_prompt_window`），`dismiss`、`dismiss_all`、`shutdown` 和屏幕变化都同时覆盖两个窗口。
- 不再丢弃通知：告示等待选择期间，通知窗口照常显示新通知；`notify()` 里“告示优先就丢弃”的分支已删除，告示 key 自动转到告示窗口。
- 前端：`App.vue` 读取 payload 的 `maxWidth`（告示为 340）和 `prompt`，告示卡片允许标题、正文换行并靠上对齐。
- 验证：`compileall` 通过；`unittest` 156 项通过；`npm run build` 成功；真实窗口实测告示矩形 `(1237,40,287x89)`、通知矩形 `(667,40,201x57)`，右边距 12px、两者不重叠；真机连发 8 条，日志出现 `shown=prompt:未知应用 visible=1 prompt=prompt:未知应用`（告示弹出时通知窗口仍有内容），stderr 为空。

M3-3 已完成（本地 JSON 配置与状态持久化）：

- 新增 `config.py`：`config_path()`（环境变量 `PYISLAND_TOAST_CONFIG` → `%APPDATA%\PyislandToast\config.json` → 用户目录兜底 → `cwd`）、`AppConfig` 数据类、`load_config` / `save_config`（先写 `.tmp` 再替换）/ `ensure_config_file` / `describe`。
- `notify_policy.py`：新增 `DECISION_IGNORED`、总开关 `enabled`（`set_enabled` + `enabledChanged`）、`set_ignored_apps()`（比较用 casefold，保留原样大小写）、`set_burst_limits()`；静默到期改成绝对时刻（`mute_clock`），新增 `muted_sources()` / `restore_mutes()` / `mute_source_until()`。`decide()` 顺序为 总开关 → 免打扰 → 忽略 → 静默 → 限流。
- `windows/toast_manager.py`：`set_privacy_mode()`（`PRIVACY_TITLE = "收到一条新通知"`，payload 只留 id、空 appName、空 icon、空 body、空 actions）、`PROMPT_TITLE_PRIVACY`、隐私模式下的告示通用标题；`set_screen_mode()`。
- `windows/toast_window.py`：`set_screen_mode()` 清掉固定屏幕并重新定位。
- `tray.py`：新增 `reloadConfigRequested` 信号和“重新加载配置”菜单项。
- `app.py`：`--screen` 默认 `None`（不传时取配置 `displayScreen`）；启动时 `ensure_config_file()` 并打印 `[config] 已创建默认配置/已加载配置：<路径>` 与一行摘要；新增模块级 `apply_config()` 与 `sync_config_from_policy()`；运行期 `persist()` 在免打扰/静默变化时写盘，`reload_config()` 由托盘触发。
- 测试：新增 `tests/test_config.py`（默认值、`from_dict` 校验、读写往返、路径解析、`describe`、`apply_config`、回写往返），`tests/test_notify_policy.py` 增加总开关/忽略应用/静默持久化/限流参数测试，`tests/test_toast_manager.py` 增加隐私模式与屏幕策略下发测试，`tests/test_controller.py` 增加“重新加载配置”信号测试；全套 208 项通过。
- 真机验证：默认路径首次运行创建 `%APPDATA%\PyislandToast\config.json` 并打印摘要；临时配置（隐私模式 + 忽略“微信” + `displayScreen=primary`）下跑 `--source fake`，5 条假通知只 `shown` 4 条，微信被忽略，配置文件哈希不变（无多余写盘），stderr 为空；临时配置里预置未到期的 `mutedSources` 后跑 `--source winrt`，摘要显示 `静默=1`，连发 3 条通知均未 `shown`。

M3-4 已完成（两种关闭语义：仅隐藏 / 删除系统通知）：

- `notifications/models.py`：新增 `REMOVE_ACTION_ID = "remove"`，`to_payload()` 增加 `canRemove`（`native_id >= 0` 为真，本地告示为假）。
- `notifications/source.py`：`NotificationSource` 协议新增 `remove_notification(native_id) -> bool`；`winrt_source.py` 用 `UserNotificationListener.remove_notification` 实现（先查权限，失败返回 `False` 不抛异常）；`fake_source.py` 按 `native_id` 删除。
- `notifications/poller.py`：新增 `removeFinished(int, bool)` 信号与线程安全的 `request_remove()`；线程未运行或事件循环已关闭时直接回报失败，通知源不支持删除时也回报失败。
- `controller.py`：`LiveController.request_remove()` 与 `removeFinished` 转发；`app.py` 把 `manager.removeRequested` 接到 `controller.request_remove`，并打印不含正文的 `[remove] native_id=… 已从通知中心删除/删除失败`。
- `windows/toast_manager.py`：新增 `removeRequested(key, native_id)` 信号；点击 `remove` 时按当前显示的通知取 `native_id`，告示、已不在窗口里的 key 和 `native_id < 0` 都不发请求；隐私模式 payload 同步带 `canRemove`。
- 前端：卡片右侧并排两个按钮，× 只隐藏横幅，🗑 隐藏并从通知中心删除。
- 测试：新增 17 项（模型 `canRemove`、假源按 id 删除、轮询线程删除成功 / 失败 / 未运行 / 源不支持、控制器转发、管理器 `removeRequested` 与隐私模式 `canRemove`、WinRT 删除的假 listener 测试），全套 225 项通过。
- 真机验证：用 win11toast 发一条测试通知，读到 `native_id` 后调用 `remove_notification` 返回 `True`，再次快照已不存在；真实窗口 + 真实前端点击 🗑，日志依次出现 `[action] … -> remove`、`[removeRequested]`、`[removeFinished] ok=True`，假源里的通知被删掉；点击 × 后假源里的通知仍在。

M3-5 已完成（前端拆分与时间戳）：

- `frontend/src/components/NotificationCard.vue`：单条卡片（图标、标题行、时间戳、正文、动作按钮、右侧两个按钮），只负责展示和把点击冒泡给 `App.vue`。
- `frontend/src/composables/useCardSize.js`：ResizeObserver + `requestAnimationFrame` 的尺寸上报。
- `frontend/src/styles/theme.css`：深浅色主题变量与进出场过渡动画，在 `main.js` 里全局引入。
- `frontend/src/App.vue`：只保留桥接、当前通知状态、关闭计时和 payload 规范化；浏览器预览加 `?prompt=1` 可预览告示卡片。
- 时间戳显示在标题行右侧（`HH:MM`），告示卡片不显示，隐私模式仍显示。
- 验证：`npm run build` 成功；真实窗口实测卡片同时存在 `remove` / `close` 两个按钮，时间戳文本与通知创建时间一致。

M3-6 已完成（设置窗口：基础开关、立即生效、关闭时写盘）：

- `bridge/settings_bridge.py`：`SettingsBridge`（对象名 `settingsBridge`）转发前端改动，并用 `configLoaded` 回传当前配置 JSON。
- `settings_controller.py`：`SettingsController.apply()` 立即作用到策略和窗口管理器并同步内存配置；`deferring` 期间跳过自动写盘，`flush()` 在窗口关闭或退出时一次性写盘；非法屏幕来源和未知设置项直接忽略。
- `windows/settings_window.py`：普通带框 QWebEngine 窗口，复用 `shared_profile()`；实例只建一次、关闭后隐藏，`open()` 居中并重推配置，`shutdown()` 先销毁 page 再由 `main()` 释放 profile。
- `tray.py` / `app.py`：托盘新增“设置…”菜单项与 `settingsRequested` 信号；`app.py` 接线托盘与 `--settings`，设置窗口关闭或退出时补写配置，退出前销毁设置窗口。
- 前端：`settings/SettingsApp.vue`（三行开关 + 显示屏幕分段按钮 + “关闭”）与 `settings/SwitchControl.vue`；`main.js` 按 `?view=settings` 切根组件；`theme.css` 补设置页变量。
- 测试：新增 `tests/test_settings_bridge.py`（5 项）与 `tests/test_settings_controller.py`（12 项），`tests/test_controller.py` 增加托盘“设置…”信号测试；全套 243 项通过。
- 真机验证（真实窗口 + 真实前端，窗口管理器用假对象）：页面 4 行、3 个开关；点三个开关和“主屏幕”后依次收到 `enabled=False`、`dnd=True`、`privacy=True`、`screen=primary`，策略与窗口管理器状态同步变化，窗口打开期间写盘 0 次；点“关闭”后窗口隐藏、写盘 1 次、`dirty` 归零；`--source fake --check --settings` 冒烟输出 `[settings] 前端已就绪`，退出时 stderr 为空。

M3-7 已完成（卡片上滑与滚轮关闭）：

- `frontend/src/components/NotificationCard.vue`：新增上滑关闭和滚轮关闭两种手势，普通卡片和告示卡片共用；关闭仍然发 `close` 事件，后端链路不变。
- 手感与阈值：只认向上位移，实时位移并降低不透明度；阈值为卡片高度的 35%（钳制在 24~72 像素），未过阈值回弹，过阈值先滑出再关闭。
- 滚轮：监听 `window` 的 `wheel`，向上滚累加位移、向下滚减回去，停止滚动 220ms 后回弹；捏合缩放不参与。
- 防误触：按钮、链接上按下不启动拖动；新通知顶掉当前卡片时放弃拖动，滑出动画期间不再发 `close`。
- 验证：`npm run build` 成功；真实窗口 + 真实前端实测——合成 `PointerEvent`：10 像素小幅上滑不关闭、从 × 按钮起拖不关闭、卡片上滑 60 像素关闭、告示卡片上滑 60 像素关闭、向下滑不关闭、告示动作按钮仍可点（收到 `mute:5`），拖动中卡片处于 `card--dragging`、`translateY(-60px)`、不透明度 0.4；合成 `WheelEvent`：上滚一格（-100）关闭、小幅上滚（-10）只位移并在停止后回弹、向下滚不关闭、按钮上上滚也关闭、告示卡片上滚关闭；真实系统滚轮（指针移到卡片中间后用 Win32 `mouse_event` 发滚轮事件）同样触发关闭。

M3 剩余范围（按用户要求延后）：

- 托盘里的“解除静默”入口和忽略应用选择界面（目前靠手改 JSON 后重载）；总开关、免打扰、隐私模式和显示屏幕已可在设置窗口里改。
- 可选：打开来源应用、复制验证码等自定义动作。
- 配置重载只影响之后展示的通知，已显示的卡片不会按新隐私模式改写。
- 12.3 真机矩阵本轮未覆盖，记为待办。

### M4：打包与分发

- 完成前端构建产物收集。
- 完成 PyInstaller/Nuitka 打包脚本。
- 验证干净 Windows 环境运行。
- 增加 sparse package 清单、签名和安装脚本。
- 验证开机自启和通知权限状态。

### M5：体验优化

- 进场与退场动画。
- 深色/浅色主题和系统主题跟随。
- 全屏应用免打扰。
- 异常监控和自动恢复。
- 安装包体积、冷启动时间和内存占用优化。

---

## 14. 可从旧版本复用的部分

旧实现保留在重构前提交 `9e61fcd` 和远程 `dev` 分支中，可按需查看：

```bash
git show 9e61fcd:pyisland_toast/method/notification_watcher.py
git show 9e61fcd:pyisland_toast/app.py
git show 9e61fcd:toast_frontend/frontend/src/bridge.js
git show 9e61fcd:toast_frontend/frontend/src/App.vue
git show 9e61fcd:packaging/build.ps1
```

如果需要一个长期可见的备份引用，可以额外创建分支或标签：

```bash
git branch backup/before-rewrite 9e61fcd
```

建议复用：

- `notification_watcher.py` 的权限请求、轮询、基线和去重思路。
- `app.py` 中的 WebEngine 启动参数、开发/生产页面加载方式、QWebChannel 注册方式。
- 前端 `qwebchannel.js` 引入方式和 bridge 就绪处理。
- `packaging/build.ps1` 中的 WinRT hidden import 与 WebEngine 打包线索。

需要重新设计的部分：

- 旧窗口定位在屏幕下方，新方案改为顶部通知岛。
- 旧窗口使用整窗输入穿透，新方案需要可点击按钮。
- 旧前端主要是单条胶囊和跑马灯，新方案是多行通知卡片与多窗口堆叠。
- 旧项目把多个功能集中在 `app.py`，新项目应拆分通知源、窗口管理和桥接层。

---

## 15. 当前提交与 M3 起步顺序

M0/M1 在提交 `87c03c1` 中完成，文档更新在 `a70c8e8`，两者都已推送到 `origin/main`。

M3-1 至 M3-3 已提交并推送（最新为 `878c019`）；M3-4 / M3-5 / M3-6 已实现、已提交并推送到 `origin/main`；M3-7 上滑与滚轮关闭已实现并提交，本次一并推送。

M2 已按下面顺序完成，每一步都能单独验证：

1. `notifications/models.py` + `notifications/dedupe.py` 纯函数，用假数据验证首次基线、新增、重复快照和删除后重建。
2. 诊断脚本迁移为 `WinRTNotificationSource`，并新增 `NotificationPollThread` 在独立线程/事件循环中输出 Qt Signal。
3. `FakeNotificationSource` 接入 `ToastManager`，验证多条排队、关闭补位和窗口位置。
4. `app.py` 用 `--source` 把真实 Source 与 Manager 连接，权限、WinRT 线程、QWebChannel 和多窗口动画分层验证。

M3 建议顺序：

1. 最小托盘：暂停/恢复监听、权限状态、打开通知设置、退出并清理轮询线程与 WebEngine 进程。（已完成，见 `controller.py` / `tray.py`）
2. 启动自检：win11toast 发一条“Pytoast正在运行”，并确认自己的通知源能读回它。（已完成，见 `startup_check.py`）
3. 托盘免打扰 + 同来源刷屏拦截与告示 + `user_action` 动作接口。（已完成，见 `notify_policy.py` / `icons.py`）
4. 单窗口替换 + 应用级共享 WebEngine profile。（已完成，见 7.3 与 `windows/webengine_profile.py`）
5. 本地 JSON 配置：屏幕来源、隐私模式、忽略应用、启用开关、免打扰和临时静默持久化。（已完成，见 `config.py`）
6. 明确“仅隐藏”和“删除系统通知”两个关闭语义。（已完成，见 M3-4）
7. 前端拆分 `NotificationCard.vue`、`useCardSize.js`、`theme.css`，并显示时间戳。（已完成，见 M3-5）
8. 设置窗口：基础开关、立即生效、关闭窗口时写盘。（已完成，见 M3-6）
9. 卡片上滑与滚轮关闭：普通卡片与告示卡片都能滑动或滚轮关闭，按钮仍可点。（已完成，见 M3-7）
10. 覆盖 12.3 的真机矩阵。（未覆盖，待办）

---

## 参考资料

- Microsoft Learn：[通知监听器 - 访问所有通知](https://learn.microsoft.com/zh-hk/windows/apps/develop/notifications/app-notifications/notification-listener)
- Microsoft Learn：[Grant package identity by packaging with external location manually](https://learn.microsoft.com/en-us/Windows/apps/desktop/modernize/grant-identity-to-nonpackaged-apps)
- PyPI：[winrt-Windows.UI.Notifications.Management](https://pypi.org/project/winrt-Windows.UI.Notifications.Management/)
- PyWinRT 文档：[PyWinRT](https://pywinrt.readthedocs.io/en/latest/)
- Qt 文档：[QWebChannel](https://doc.qt.io/qt-6/qwebchannel.html)
- Qt 文档：[QWebEngineView](https://doc.qt.io/qt-6/qwebengineview.html)
- Qt 文档：[Window and Dialog Widgets / Translucent Windows](https://doc.qt.io/qt-6/qwidget.html#translucent-windows)
