# Pyisland Toast（Windows 顶部通知岛）

把 Windows 通知中心里的 Toast 读出来，在屏幕顶部弹成圆角横幅——类似手机顶部那种通知岛。
整个应用只有一个顶部窗口：新通知出现时旧通知立刻消失、直接换成新内容，宽度随内容自适应。

> 技术栈：Python 3.14、PySide6 6.12.1、Qt WebEngine、QWebChannel、Vue 3 + Vite、WinRT `UserNotificationListener`、win11toast。

## 现在能做什么

- 读取 Windows 通知中心的真实 Toast，在屏幕顶部弹出横幅（默认跟随鼠标所在屏幕）。
- 只有一个顶部窗口：新通知到达时立刻顶掉旧通知，不往下堆叠，也没有等待队列。
- 卡片右侧两个按钮：`×` 只隐藏横幅，`🗑` 隐藏并把这条通知从通知中心删掉；标题行右侧显示通知到达时间。
- 免按键关闭：在卡片上按住鼠标向上滑动，或指针放在窗口上向上滚滚轮，即可关闭横幅（等同 ×）；免打扰告示卡片同理。按钮上按下不会误触发滑动，滚轮在按钮上照样生效。
- 托盘菜单：状态、暂停/继续监听、免打扰开关、设置…、重新加载配置、检查通知权限、打开通知设置、退出。
- 同来源刷屏拦截：10 秒内同一来源满 5 条就直接打断，并在**屏幕右上角**弹出告示“检测到 xxx 弹窗次数过多，是否要设为短时间不弹出”，可选 5分钟 / 半小时 / 一小时。告示有自己的窗口，不挡顶部通知，等待选择期间通知照常显示、不再丢弃（触发限流的那个来源在 60 秒冷却内不再弹横幅）。
- 本地配置（`%APPDATA%\PyislandToast\config.json`）：总开关、屏幕来源、隐私模式、忽略应用、免打扰和临时静默都会保存，重启后继续生效；改完文件在托盘点“重新加载配置”即可应用。
- 设置窗口（托盘“设置…”）：总开关、免打扰、隐私模式和显示屏幕四项，改动立即生效，关闭窗口时一次性保存。
- 隐私模式：卡片只显示“收到一条新通知”，不显示应用名、原标题和正文，适合投屏或录屏。
- 忽略应用：按应用名匹配（不区分大小写），命中的通知不弹横幅，也不计入刷屏次数。
- 启动自检：启动时发一条“Pytoast正在运行”，并确认自己的通知源能读回它——既是提示，也是链路自检。
- 托盘、启动自检通知和卡片默认图标都用 `frontend/public/img/` 里的 `PyislandLogo`。
- 没有真实通知时可以用假源演示连续替换（`--source fake`）。

## 开发进度

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| M0 | 项目骨架与顶部空窗口 | 已完成 |
| M1 | Vue 卡片与宽度自适应 | 已完成 |
| M2 | WinRT 通知源、轮询线程、队列与多窗口堆叠 | 已完成 |
| M3-1 | 最小托盘、监听控制器、启动自检 | 已完成 |
| M3-2 | 托盘免打扰、同来源刷屏拦截与告示、真实图标、动作接口 | 已完成 |
| M3-2 补充 | 单窗口替换（新通知顶掉旧通知）、应用级共享 WebEngine profile | 已完成 |
| M3-2 补充二 | 告示改到右上角独立窗口，不再挡通知、不再丢弃通知 | 已完成 |
| M3-3 | 本地 JSON 配置（总开关、屏幕来源、隐私模式、忽略应用、免打扰与静默持久化） | 已完成 |
| M3-4 | “仅隐藏”和“删除系统通知”两种关闭语义 | 已完成 |
| M3-5 | 前端拆分与时间戳显示 | 已完成 |
| M3-6 | 设置窗口（Vue 页面、基础开关、关闭时写盘） | 已完成 |
| M3-7 | 卡片上滑与滚轮关闭（普通卡片与告示卡片） | 已完成 |
| M4 | 打包与分发 | 未开始 |
| M5 | 动画、主题跟随、全屏免打扰等体验优化 | 未开始 |

详细方案见 [`docs/notification-island-technical-plan.md`](docs/notification-island-technical-plan.md)，逐次开发记录见 [`docs/development-log.md`](docs/development-log.md)。

## 环境要求

- Windows 11（WinRT `UserNotificationListener` 需要 Windows 10 1809 及以上）。
- Python 3.14 及以上，推荐用 [uv](https://docs.astral.sh/uv/) 管理环境。
- Node.js 22 + npm：只在需要构建前端时用。`frontend/dist/` 不入库，克隆后要先构建一次。

## 快速开始

```powershell
uv sync

cd frontend
npm install
npm run build
cd ..

uv run python -m pyisland_toast
```

也可以用安装好的入口命令：`uv run pyisland-toast`。

第一次运行时 Windows 会弹窗询问是否允许读取通知。允许后：

1. 系统会弹一条原生横幅“Pytoast正在运行”，同时通知岛在屏幕顶部再弹一次同样的卡片；
2. 控制台输出 `[selfcheck] 通过：已读回启动通知 ...`，说明“读取 → 弹到顶部”这条链路是通的；
3. 之后其他应用的新通知都会出现在屏幕顶部。

如果拒绝了授权，托盘会显示“未获得通知读取权限”，在托盘里点“打开通知设置”开启后，再点“继续监听”。

## 常用命令

| 命令 | 作用 |
| --- | --- |
| `uv run python -m pyisland_toast` | 读取真实通知，带托盘 |
| `uv run python -m pyisland_toast --source fake` | 用内存假源演示新通知连续替换旧通知 |
| `uv run python -m pyisland_toast --source demo` | 只显示一条内置示例卡片（M1 行为） |
| `uv run python -m pyisland_toast --dev` | 加载 Vite 开发服务器，需要先在 `frontend/` 里 `npm run dev` |
| `uv run python -m pyisland_toast --source fake --check --check-seconds 12` | 自动化检查：打印关键事件后自动退出，不显示托盘 |
| `uv run python -m unittest discover -s tests` | 运行全部单元测试（当前 243 项） |
| `uv run python scripts/send_test_toast.py` | 用 win11toast 发几条真实测试通知 |
| `uv run python scripts/check_winrt_notifications.py` | WinRT 通知读取能力诊断（权限、数量、持续监听） |

## 命令行参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--source {winrt,fake,demo}` | `winrt` | 通知来源：真实通知 / 内存假源 / 单条示例 |
| `--screen {cursor,primary}` | 取配置 `displayScreen`（缺省 `cursor`） | 横幅显示在鼠标所在屏幕还是主屏幕，命令行优先于配置文件 |
| `--interval` | `2.0` | 轮询间隔（秒） |
| `--no-request-access` | 关 | 只查询通知权限，不主动弹系统授权框 |
| `--no-tray` | 关 | 不显示系统托盘图标（`--check` 模式默认不显示） |
| `--no-startup-toast` | 关 | 启动时不发“Pytoast正在运行”自检通知（仅对 `winrt` 源生效） |
| `--settings` | 关 | 启动后直接打开设置窗口（调试用） |
| `--dev` | 关 | 加载 `http://127.0.0.1:5173` 的 Vite 开发服务器 |
| `--debug-bounds` | 关 | 在页面边缘显示调试边框，用来观察实际窗口尺寸 |
| `--fake-count` | `5` | `fake` 模式依次推送几条通知 |
| `--duration` | `12.0` | `demo` 模式示例通知的自动关闭时间（秒） |
| `--check` | 关 | 检查模式：打印关键事件后自动退出 |
| `--check-seconds` | `6.0` | 检查模式运行多久后退出（秒） |

## 配置文件

默认路径：`%APPDATA%\PyislandToast\config.json`（首次启动时自动创建）。调试或测试可以用环境变量 `PYISLAND_TOAST_CONFIG` 指向别的文件。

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

| 字段 | 说明 |
| --- | --- |
| `enabled` | 总开关。关掉后不弹任何横幅，轮询和去重照常进行。 |
| `displayScreen` | `cursor`（鼠标所在屏幕）或 `primary`（主屏幕）。 |
| `privacyMode` | 隐私模式：卡片标题固定为“收到一条新通知”，不显示应用名、原标题和正文；告示标题也不带来源名。 |
| `ignoreApps` | 忽略的应用名（同时兼容 app_id），不区分大小写。命中的通知不弹，也不计入刷屏次数。 |
| `doNotDisturb` | 免打扰开关。托盘里勾选会写回文件，重启后保留。 |
| `burst` | 刷屏拦截的阈值、时间窗（秒）和打断后的冷却（秒）。阈值最小 2，秒数最小 0.1。 |
| `mutedSources` | `来源名 → 到期时刻（Unix 秒）`。告示按钮产生的静默会写回这里，重启后未到期的继续生效；已过期的项读取时自动丢弃。 |

说明：

- 生效方式：改完文件后在托盘点“重新加载配置”，不做文件监听，也不会自动热加载。
- 写盘时机：免打扰开关变化、告示按钮产生静默时自动保存；设置窗口里的改动在关闭窗口（或退出）时一次性保存；普通启动不会改写文件。
- 校验：类型不对的字段回退到默认值并在控制台给出警告，不会因为写错一个字段导致启动失败。
- 隐私：日志只打印配置路径和开关摘要，不记录通知正文。

## 工作原理

```text
WinRT UserNotificationListener
        │  轮询线程（QThread + 线程内 asyncio）
        ▼
  快照列表 ──► 启动自检的 snapshot_transform（给自己发的通知补标签）
        │
        ▼
  去重与差异（首次只建基线，不弹历史通知）
        │
        ▼
  NotifyPolicy：总开关 → 免打扰 → 忽略应用 → 临时静默 → 按来源限流（5 条 / 10 秒）
        │  触发限流时丢弃该条通知，并在右上角另开一个窗口弹 sticky 告示
        ▼
  ToastManager：通知窗口只有一个，新通知立刻顶掉旧通知；告示走右上角窗口
        │
        ▼
  ToastWindow：QWebEngine + QWebChannel + Vue 卡片，上报尺寸后窗口按内容收缩
        │  按钮点击 → user_action → 告示按钮静默来源 / 🗑 请求删除系统通知
```

- 读取和发送是两条独立链路：读取只走 PyWinRT，发送（启动自检、测试脚本）用 win11toast。
- 关闭有两个按钮：`×` 只隐藏自己的窗口（`user_close`），`🗑` 先隐藏横幅，再经 `removeRequested` → 控制器 → 轮询线程 → 通知源把这条通知从通知中心删掉（`user_action(id, "remove")`）；删除失败只记日志，不重新弹窗。
- 窗口实例只创建一次并一直复用，关闭后下次通知继续用它；整个应用共用一个 off-the-record WebEngine profile，退出时先销毁窗口再释放 profile。
- 通知窗口固定在屏幕顶部居中，告示窗口固定在右上角（距右边 12px），两者互不遮挡、各自独立关闭。
- 免打扰和临时静默只拦“弹横幅”这一步：轮询和去重照常进行，所以期间到达的通知不会补弹。
- 配置只在启动时读一次，改完文件后用托盘“重新加载配置”生效；免打扰开关变化和告示按钮产生的静默会自动写回配置文件。
- 设置窗口是另一个 QWebEngine 窗口（同一个 `index.html` 用 `?view=settings` 切页）：前端把改动发给 `settingsBridge`，`SettingsController` 立刻作用到策略和窗口管理器，写盘推迟到窗口关闭或退出。
- 日志里只记录应用标识、数量和自检码，不记录通知正文。

## 项目结构

```text
Pyisland_toast/
├─ pyproject.toml / uv.lock
├─ docs/
│  ├─ notification-island-technical-plan.md   # 技术方案
│  └─ development-log.md                      # 开发日志
├─ scripts/
│  ├─ check_winrt_notifications.py            # WinRT 诊断
│  └─ send_test_toast.py                      # 发送测试通知
├─ pyisland_toast/
│  ├─ app.py             # 启动入口与命令行参数
│  ├─ config.py          # 本地 JSON 配置：路径、读写、校验、摘要
│  ├─ controller.py      # 监听状态机、权限探测、快照转换钩子
│  ├─ tray.py            # 托盘图标、菜单（含免打扰、重新加载配置）与状态文案
│  ├─ notify_policy.py   # 总开关、免打扰、忽略应用、按来源限流、临时静默
│  ├─ icons.py           # 图标文件查找与 Data URL
│  ├─ startup_check.py   # 启动自检：发送 + 读回确认
│  ├─ settings_controller.py  # 设置改动：立即生效 + 关闭窗口时写盘
│  ├─ paths.py           # 源码运行与打包的路径兼容
│  ├─ bridge/            # QWebChannel 桥接：toastBridge（通知）/ settingsBridge（设置）
│  ├─ notifications/     # 模型、去重、通知源（WinRT / 假源）、轮询线程
│  └─ windows/           # 顶部通知窗口、右上角告示窗口、设置窗口、单窗口管理、共享 WebEngine profile、屏幕选择、Win32 细节
├─ frontend/             # Vue 3 + Vite 卡片前端（dist 不入库）
│  ├─ src/components/    # NotificationCard.vue：单条卡片（含上滑与滚轮关闭）
│  ├─ src/composables/   # useCardSize.js：尺寸上报
│  ├─ src/settings/      # SettingsApp.vue / SwitchControl.vue：设置页
│  ├─ src/styles/        # theme.css：主题变量与进出场动画
│  └─ public/img/        # PyislandLogo.png / PyislandLogo.ico
└─ tests/                # 标准库 unittest
```

## 已知限制

- **无包身份进程发出的通知读不到应用信息**：这类通知（包括本程序用 win11toast 发的）连 `app_info` 都会抛 `OSError(22, '尚未实现')`，只能显示“未知应用”和默认图标。启动自检通知已在内部重新标记为 `Pyisland Toast`，其他应用的通知不做改写；应用名和图标的正确显示仍需用微信等真实应用验证。
- **只有 🗑 才会删系统通知**：`×` 只是隐藏横幅，通知中心的记录还在；`🗑` 删除失败（例如通知已经被系统清掉）时横幅照样隐藏，只在控制台记一行 `[remove] … 删除失败`，不会重新弹窗。本地生成的告示卡片没有删除按钮。
- **上滑和滚轮关闭只等于 ×**：这两种方式只隐藏横幅，不会删除通知中心里的通知，要删除仍然点 🗑。卡片紧贴窗口边框，上滑时会被窗口上沿裁掉（看起来是从上沿滑出去）；在按钮上按下不会启动拖动，向下和横向拖动也不会关闭卡片。鼠标滚轮一格约 100 像素、已经超过阈值，所以滚一格就关；触控板小幅滚动不会立刻关，向下滚可以把位移减回去。
- **同一时间只显示最新一条**：没有队列和堆叠，同时到达多条时只有最后一条会留在屏幕上；告示在右上角独立窗口，不会顶掉通知。
- **触发限流的来源有 60 秒冷却**：告示弹出后，该来源在冷却期内不再弹横幅（其他来源不受影响）；冷却结束或点按钮静默后按新通知继续。
- **免打扰和静默期间的通知不会补弹**：它们已经被记入去重基线，关掉开关后只展示之后新出现的通知。
- **限流按应用名分组**：无包身份进程发出的通知应用名都是“未知应用”，多个这类来源会被算成同一个来源，可能误触发刷屏拦截；有包身份的真实应用按各自应用名分组。
- **托盘里没有“解除静默”和“忽略应用”入口**：静默只能等到期，或手改配置文件后点“重新加载配置”；总开关、免打扰、隐私模式和显示屏幕已可在设置窗口里改，忽略应用和限流参数仍然只能改 JSON。
- **配置重载只影响之后展示的通知**：已经显示在屏幕上的卡片不会按新的隐私模式改写，要等下一条通知。
- **隐私模式只管自己的横幅**：它不会抹掉通知中心里的原始记录，投屏时如果对方直接看通知中心仍然能看到内容。
- **已过期的静默不会立刻从文件里清掉**：读取时会自动丢弃，下次保存配置时才写回。
- **权限被撤销后轮询会停止**：需要在托盘里点“继续监听”重新开始。
- **发送方标识是 win11toast 默认的 `Python`**：正式打包后需要换成自己的 AUMID，否则通知中心里自检通知仍归在 Python 名下。
- **托盘图标是静态的**：不随状态换色或叠加角标。
- **多屏与缩放矩阵未完整覆盖**：100%/125%/150% 缩放、任务栏位置、屏幕热插拔等场景还没有系统验证。
- **尚未打包**：没有 PyInstaller/Nuitka 脚本，也没有 sparse package 身份和开机自启。

## 许可证

[MIT](LICENSE) © Python island
