# Pyisland Toast 技术方案：Windows 顶部通知岛

> 技术栈：Python 3.13、PySide6、Qt WebEngine、QWebChannel、Vue 3、Vite、WinRT UserNotificationListener。
>
> 目标形态：Windows 专用、类似手机顶部通知横幅；窗口宽度随通知内容自适应，支持不同 DPI、分辨率和多显示器。

更新日期：2026-12-27

---

## 1. 先明确能力边界，避免方向性返工

### 1.1 能做到的事

- 申请系统通知读取权限后，读取 Windows 通知中心中的 Toast 通知。
- 获取来源应用、标题、正文、图标、通知 ID、创建时间等信息。
- 在屏幕顶部显示自定义 PySide6 + Vue 通知窗口。
- 支持多显示器、高 DPI、宽度自适应、多条排队或堆叠。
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

5. **Python 3.14 需要先验证依赖轮子。**

   当前机器系统 Python 是 `3.13.16`，项目 `.venv` 是 `3.14.7`。PySide6、PyWinRT、打包工具对新 Python 版本的轮子支持可能存在时间差。

   第一个可运行里程碑建议优先使用 **Python 3.13**；等 `PySide6`、`winrt-*`、PyInstaller/Nuitka 都明确支持后再升级 3.14。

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
        │ 创建/更新/关闭 ToastWindow
        ▼
ToastWindow（每个可见通知一个顶层窗口）
        │ QWebChannel
        ▼
Vue 3 NotificationCard
        │ ResizeObserver 上报实际宽高
        ▼
Python 调整窗口尺寸和顶部位置
```

### 2.2 为什么 MVP 建议“一条通知一个原生窗口”

顶部通知通常同时只有 1～3 条。每条通知使用独立透明窗口有几个好处：

- 窗口矩形紧贴单张卡片，卡片之间的空隙不会拦截鼠标。
- 单条通知关闭、动画、自动消失不会影响其他窗口。
- 多显示器定位和屏幕热插拔处理更简单。
- 不需要把多个卡片的不规则可见区域同步成 Windows 窗口 Region。

代价是多条通知会创建多个 QWebEngineView。MVP 限制最多同时显示 3 条即可；后续如果内存占用明显，再改成“每块屏幕一个宿主窗口 + 动态 Region/掩码”或窗口池。

---

## 3. 技术依赖

### 3.1 Python 侧

建议使用 Python 3.13，依赖大致如下：

```toml
dependencies = [
    "PySide6>=6.8,<7",
    "qasync>=0.28,<0.29",

    # WinRT 通知读取
    "winrt-runtime>=3,<4",
    "winrt-Windows.Foundation>=3,<4",
    "winrt-Windows.Foundation.Collections>=3,<4",
    "winrt-Windows.UI.Notifications>=3,<4",
    "winrt-Windows.UI.Notifications.Management>=3,<4",

    # 读取应用图标、图片流时可能需要，按实际 import 补齐
    "winrt-Windows.Storage.Streams>=3,<4",
]
```

说明：

- `qasync` 用来把 asyncio 事件循环接入 Qt 主循环，适合在 UI 线程调用 `RequestAccessAsync()`。
- 如果后续希望彻底去掉 `qasync`，可以把 WinRT 放到独立 QThread 的 asyncio 循环中，再通过 Qt Signal 回到 UI 线程；但第一版不建议同时改线程模型和 UI 架构。
- `winrt-*` 每个命名空间对应独立 PyPI 包，不能只安装一个总包后假设所有命名空间都可用。

### 3.2 前端侧

- Vue 3 + Vite。
- 第一版不建议引入重型 UI 组件库。
- 动画优先使用 Vue `<TransitionGroup>` 和 CSS transition；如果需要弹性手势动画，再引入 `motion-v`。
- QWebChannel 使用 Qt 提供的 `qwebchannel.js`，建议复制到 `frontend/public/vendor/qwebchannel.js`，避免 Vite 构建时解析 `qrc://` 路径。

---

## 4. 推荐项目结构

如果确认推倒重来，建议按职责拆成下面的结构，而不是把 WinRT、窗口定位、Vue 桥接全部写进 `app.py`：

```text
Pyisland_toast/
├─ pyproject.toml
├─ README.md
├─ docs/
│  └─ notification-island-technical-plan.md
├─ packaging/
│  ├─ build.ps1
│  └─ identity/
│     ├─ AppxManifest.xml
│     └─ Assets/
├─ src/
│  └─ pyisland_toast/
│     ├─ __init__.py
│     ├─ __main__.py
│     ├─ app.py
│     ├─ config.py
│     ├─ logging_setup.py
│     │
│     ├─ notifications/
│     │  ├─ models.py
│     │  ├─ winrt_source.py
│     │  ├─ notification_service.py
│     │  └─ dedupe.py
│     │
│     ├─ windows/
│     │  ├─ screen_utils.py
│     │  ├─ toast_window.py
│     │  ├─ toast_manager.py
│     │  └─ native_win32.py
│     │
│     ├─ bridge/
│     │  └─ toast_bridge.py
│     │
│     ├─ tray.py
│     └─ paths.py
│
└─ frontend/
   ├─ package.json
   ├─ vite.config.js
   ├─ index.html
   ├─ public/
   │  └─ vendor/
   │     └─ qwebchannel.js
   └─ src/
      ├─ main.js
      ├─ App.vue
      ├─ bridge.js
      ├─ components/
      │  ├─ NotificationCard.vue
      │  └─ NotificationStack.vue
      └─ styles/
         └─ theme.css
```

如果使用 `src/` 布局，`pyproject.toml` 的 Hatch 包路径也要同步改成 `src/pyisland_toast`。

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
  "actions": [
    { "id": "close", "label": "关闭" }
  ]
}
```

Python 桥接对象最小接口：

```python
class ToastBridge(QObject):
    presentRequested = Signal(str)   # 展示或更新通知
    dismissRequested = Signal(str)   # Python 要求前端播放退场动画

    @Slot(str)
    def report_size(self, payload: str):
        """Vue 上报卡片实际尺寸。"""

    @Slot(str)
    def action_triggered(self, payload: str):
        """Vue 上报关闭、点击按钮等操作。"""

    @Slot()
    def frontend_ready(self):
        """前端完成 QWebChannel 和 Vue 挂载。"""
```

### 5.3 Vue 上报尺寸

```json
{
  "width": 360,
  "height": 112,
  "animated": true
}
```

尺寸应包含卡片阴影和外边距，否则原生窗口可能裁掉阴影。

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

核心 API：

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
最小宽度：180～240px
最大宽度：min(420px, 屏幕可用宽度 - 24px)
短文本：按内容收缩
长文本：在最大宽度内换行，不做无限横向滚动
```

旧项目里的跑马灯适合极短胶囊，但通知中心通常有标题和多行正文，第一版建议优先换行，不建议一上来做跑马灯。

### 7.3 多条通知堆叠

`ToastManager` 维护：

- 当前可见窗口列表。
- 等待队列。
- 每条通知所在屏幕和纵向偏移。
- 最大可见数量，例如 3。
- 同应用、同标题、同正文的合并规则。

堆叠位置：

```text
top = screen.availableGeometry().top() + 12
每条窗口的 y = top + 前面窗口高度之和 + gap * 序号
```

某条通知关闭后，其余窗口应平滑上移，而不是瞬间跳动。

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

建议第一版只做：

- `NotificationCard.vue`：单条卡片。
- `bridge.js`：QWebChannel 封装。
- `sizeReporter.js`：ResizeObserver 尺寸上报。
- `theme.css`：颜色、圆角、阴影、深色模式。

暂时不需要复杂的前端状态管理库。每个原生窗口只展示一条通知，Vue 内部只维护当前卡片和退场状态。

### 9.3 安全渲染

- 标题和正文使用 Vue 文本插值 `{{ }}`，不要使用 `v-html`。
- 不直接执行通知 XML 中的脚本或远程内容。
- 图标只接受我们转换后的 Data URL 或受控本地资源。
- 外链点击交给 Python 校验后通过系统浏览器打开。

### 9.4 开发与生产加载

开发模式：

```text
http://localhost:5173
```

生产模式：

```text
frontend/dist/index.html
```

通过 `QUrl.fromLocalFile()` 加载。Vite 构建时使用相对 base，例如 `base: './'`，避免 `file://` 下静态资源路径错误。

---

## 10. 托盘、设置和免打扰

第一版可以先做最小托盘：

- 暂停/继续通知监听。
- 立即检查权限状态。
- 打开 Windows 通知设置。
- 退出应用并清理 asyncio 任务、WebEngine 进程和托盘图标。

设置项可先保存在本地 JSON：

```json
{
  "enabled": true,
  "displayScreen": "cursor",
  "maxVisible": 3,
  "position": "top-center",
  "autoDismiss": true,
  "ignoreApps": [],
  "showAppIcon": true,
  "privacyMode": false
}
```

隐私模式下只显示“收到一条新通知”，不显示正文，适合投屏或录屏场景。

可选增强：

- 全屏应用或游戏时自动静默。
- 演示模式/专注模式。
- 电池供电时减少动画和 WebEngine 刷新。
- 按应用过滤、合并和设置停留时长。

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
- 队列规则：最大可见数、同通知更新、关闭后补位。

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

---

## 13. 分阶段开发里程碑

### M0：项目骨架与顶部空窗口

目标：先验证最关键的窗口形态。

- 使用 Python 3.13 重建项目环境。
- 初始化最小 PySide6 应用。
- 创建无边框、透明、置顶、不抢焦点的顶部窗口。
- 在主屏和鼠标所在屏顶部居中显示一个静态卡片。
- 验证多屏和缩放不错位。

验收标准：

- 运行后窗口出现在顶部居中。
- 不抢当前窗口焦点。
- 移动窗口、切换显示器、修改缩放后不出现明显错位。

### M1：Vue 卡片与尺寸自适应

目标：打通 QWebChannel 和尺寸闭环。

- 初始化 Vite + Vue3。
- 完成标题、正文、应用名、图标的静态卡片。
- 引入 `qwebchannel.js`。
- Vue 通过 `ResizeObserver` 上报尺寸。
- Python 根据内容调整窗口大小并保持顶部居中。
- 支持关闭按钮和自动消失。

验收标准：

- 短文本窗口窄，长文本在最大宽度内换行并增高。
- 不出现白色背景、阴影被裁剪或尺寸反馈死循环。
- 关闭按钮可点击，且窗口透明区域不阻挡桌面操作。

### M2：通知队列、堆叠和多屏管理

目标：从单条 Demo 变成可连续显示的通知管理器。

- 实现 `ToastManager`。
- 最多显示 3 条，其余排队。
- 关闭后其他窗口平滑上移。
- 支持自动消失、手动关闭、同内容合并。
- 支持主屏/鼠标屏/前台窗口屏策略。
- 接入屏幕热插拔和分辨率变化重排。

### M3：接入 WinRT 真实通知

目标：读取真实系统通知。

- 实现权限检查、首次授权和拒绝状态提示。
- 实现 ToastGeneric 标题正文解析和应用图标读取。
- 首次启动建立基线，不弹历史通知。
- 轮询快照并输出新增通知。
- 权限撤销后停止监听并更新托盘状态。

验收标准：

- 收到新 Toast 后顶部显示卡片。
- 启动时不批量弹出旧通知。
- 同一通知不会因轮询重复弹出。
- 拒绝或撤销权限时有明确引导。

### M4：托盘、设置和系统操作

- 托盘暂停/恢复、退出、打开通知设置。
- 配置屏幕来源、最大数量、免打扰和隐私模式。
- 支持“仅隐藏”和“删除系统通知”两种关闭行为。
- 可选：打开来源应用、复制验证码等自定义动作。
- 日志中不记录通知正文。

### M5：打包与分发

- 完成前端构建产物收集。
- 完成 PyInstaller/Nuitka 打包脚本。
- 验证干净 Windows 环境运行。
- 增加 sparse package 清单、签名和安装脚本。
- 验证开机自启和通知权限状态。

### M6：体验优化

- 进场、退场、堆叠位移动画。
- 深色/浅色主题和系统主题跟随。
- 全屏应用免打扰。
- 异常监控和自动恢复。
- 安装包体积、冷启动时间和内存占用优化。

---

## 14. 可从旧版本复用的部分

当前 Git `HEAD` 中仍保留旧实现，可按需查看：

```bash
git show HEAD:pyisland_toast/method/notification_watcher.py
git show HEAD:pyisland_toast/app.py
git show HEAD:toast_frontend/frontend/src/bridge.js
git show HEAD:toast_frontend/frontend/src/App.vue
git show HEAD:packaging/build.ps1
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

## 15. 建议的第一步提交

开始编码前先做两件事：

1. 保留旧代码引用：创建 `archive/before-rewrite` 分支或标签指向当前 `9e61fcd`。
2. 使用 Python 3.13 初始化 M0 骨架，只实现“顶部透明窗口 + 多屏定位”，不要立刻接入 WinRT 和前端构建。

M0 验证通过后，再进入 Vue 尺寸自适应和真实通知接入，能显著降低窗口、WebEngine、权限、打包问题混在一起排查的复杂度。

---

## 参考资料

- Microsoft Learn：[通知监听器 - 访问所有通知](https://learn.microsoft.com/zh-hk/windows/apps/develop/notifications/app-notifications/notification-listener)
- Microsoft Learn：[Grant package identity by packaging with external location manually](https://learn.microsoft.com/en-us/Windows/apps/desktop/modernize/grant-identity-to-nonpackaged-apps)
- PyPI：[winrt-Windows.UI.Notifications.Management](https://pypi.org/project/winrt-Windows.UI.Notifications.Management/)
- PyWinRT 文档：[PyWinRT](https://pywinrt.readthedocs.io/en/latest/)
- Qt 文档：[QWebChannel](https://doc.qt.io/qt-6/qwebchannel.html)
- Qt 文档：[QWebEngineView](https://doc.qt.io/qt-6/qwebengineview.html)
- Qt 文档：[Window and Dialog Widgets / Translucent Windows](https://doc.qt.io/qt-6/qwidget.html#translucent-windows)
