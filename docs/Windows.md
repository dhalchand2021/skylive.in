# Freefall for Windows

Windows 10/11 x64 提供 Tkinter 桌面界面、托盘和一个持久的 v1 brain Session。
同一个会话连接 Private/Background/Guide、任务、语音与 MCP。默认使用离线 Demo 和 dry-run；
选择真实模型并明确允许控制后，Drive 才会发送输入。

## 便携版

用资源管理器“全部解压” `dist\Freefall-Windows-x64.zip`，在解压出来的 Freefall 文件夹内运行 `Freefall.exe`。
这是 onedir 包：`FreefallWorker.exe`、`_internal` 和主 EXE 必须一起保留。
包含 Python/Tcl/Tk、voice extra、sounddevice/PortAudio x64、UI Automation x64 DLL、
comtypes、MCP 和各 provider 模块；系统 SAPI 的引擎及已安装语音由 Windows 提供。
用户运行便携版不需要另装 Python、numpy 或 Rust。

解压目录中的 `Install.ps1` 添加当前用户的开始菜单快捷方式，不搬动目录、不申请管理员权限。
快捷方式指向这份 `Freefall.exe`；移动目录后需要重新创建快捷方式。
`Uninstall.ps1` 仅移除仍指向该安装的快捷方式，保留设置、任务与已保存密钥。
这个便携桌面工作台目前没有专用 MSI/MSIX 或自动更新器；正式 Release 另提供面向 Rust 命令行客户端的 MSI。桌面 ZIP 尚未进行代码签名。

## 从源码安装

需要 PowerShell 5.1/7、Windows x64 Python 3.11+（含 Tkinter 和 Python Launcher）。
在仓库根目录执行：

~~~powershell
.\scripts\install.ps1 -Dev
.\.venv\Scripts\python.exe -m freefall.windows_app
~~~

脚本通过 `py.exe` 选 Python，只在项目 `.venv` 安装依赖。
已有可用的 3.11+ 环境会复用；不可用的既有环境保留并报错，不自动重建。
默认包含 `[voice]`；`-Dev` 加测试依赖，`-NoVoice` 仅在源码安装中省略音频依赖，
`-Voice` 保留为兼容参数。可以传 `-PythonVersion 3.12` 或 `-NoShortcut`。
快捷方式运行 `.venv\Scripts\pythonw.exe -m freefall.windows_app`，不弹控制台。
项目也提供 `freefall-desktop` GUI script。

若执行策略阻止脚本，可仅为本次进程使用：

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\install.ps1 -Dev
~~~

卸载源码安装的快捷方式：

~~~powershell
.\scripts\uninstall.ps1
~~~

它只删除仍指向本仓库解释器与桌面入口的快捷方式。源码、`.venv`、配置、任务数据、
环境变量和 Credential Manager 密钥保留；另一个源码/便携安装的快捷方式也会保留。

## 界面与运行模式

桌面主界面采用 Agent 工作台布局：左侧是新任务、模型快速切换和任务/历史列表，
中间显示对话，底部固定任务输入与发送、暂停、按住说话和 Live 控件；步骤和 Activity
保留在对话区下方。Models & settings 页提供 profile 编辑、连接测试、默认项和语音/快捷键设置。
启动、模型、捕获和任务错误会显示在对话、Activity 与鼠标旁 Companion 状态中；如果 worker
在初始任务被接受前退出，输入会恢复到 composer。

| 功能 | 行为及限制 |
| --- | --- |
| Dry-run | 读取当前画面并规划，记录拟执行命令，不注入输入。执行中真实键盘/点击/滚轮操作会中断；指针移动按下方容差判定。离线 Demo 仅用于此模式。 |
| Guide | 通过屏幕标记、指引和任务记录提供协助；不会代替用户点击/打字。 |
| Drive | 需要每次会话明确允许控制；使用 SendInput，真实用户键鼠操作会中断，Esc 一秒内两次急停。钩子不可用时拒绝 Drive。 |
| Background | 必须选择目标 app，通过 UIA 的受支持元素操作处理目标；无元素/不支持的操作会报错，不退回全屏坐标注入。用户可继续操作其他 app；打开 app/文件夹或 HTTP/HTTPS 地址时向 Windows 请求不切换前台，浏览器可能复用已有窗口。UIA 继续绑定会话当前目标，不会自动改绑新打开的 app 或浏览器；需操作另一 app 时重新选择目标或切换到 Drive。 |
| Private | 选择目标 app，使用 UIA 列举其窗口，再以 MSS 桌面采集与 PrintWindow 窗口内容合成目标画面；采集失败不退回整屏，也不会写入截图文件。最小化、受保护内容、某些 GPU/UWP 渲染和多窗口场景可能没有可用帧；当前不使用 Windows.Graphics.Capture。 |
| 任务 | 同一 worker 保持 v1 Session，多轮文本、任务状态/备注、停止和已有任务操作共用会话与 SQLite 数据。 |
| MCP | `freefall mcp` 通过 stdio 暴露观察、任务、act 与 stop 等工具；桌面会话运行时连接其本地 v1 控制端点，无会话时使用本地 Session。Drive 仍需桌面明确授权。 |

屏幕/显示器与目标 app 可在界面中选择。Private 是采集范围，Guide/Background/Drive 是执行模式，
两者并非同一开关。多显示器坐标和缩放由 Win32 物理像素映射处理。
普通权限进程对高完整性窗口的输入受 UIPI 限制；UAC/锁屏/安全桌面不属于可操作的普通桌面。
UIA 能力依赖目标 app 暴露的 accessibility 元素，不保证每个应用都支持 Background。

## 托盘、快捷键与密钥

托盘菜单提供显示主窗口、停止任务和退出。关闭主窗口会隐藏到托盘；托盘不可用时关闭会退出。
显示快捷键和按住说话的快捷键可以在设置中调整；注册冲突会报告，不作为已成功注册处理。
设置可以选择实时 Live provider、系统 SAPI 或 OpenAI 语音、音色与速度，并可开关高风险操作确认。
指针容差有三档：Sensitive（2 次移动）、Standard（3 次/0.25 秒）和 Assistive（3 次/0.5 秒且直线移动至少 48 像素）。键盘、点击与滚轮输入不受容差影响。Dry-run 与 Drive 会在用户接管时中断；Background 允许用户继续操作其他应用。任务执行期间，提交按钮和 PTT 暂停使用；正在编辑的文本保留，待当前任务结束后可发送。

在界面保存的 provider 密钥使用当前用户的 Windows Credential Manager；桌面设置只保存模型、
模式、快捷键等偏好，不保存密钥或 Drive 许可。worker 通过进程环境获得所需密钥，日志会脱敏。

桌面工作区顶部可快速切换已启用的模型 profile；在 Settings 中可添加或编辑 profile、测试
连接、设默认、禁用或删除。Provider spec 使用 `vendor:model`，例如 `openai:model`、
`openrouter:model`、`gemini:model`、`ollama:model`、`lmstudio:model`、`vllm:model`、
`fake:demo` 或 `chatgpt:`。profile 文件 `desktop-models.json` 只保存名称、provider spec、
启用状态和默认项；密钥仍只保存在 Windows Credential Manager。也可在启动前设置环境变量，例如：

~~~powershell
$env:OPENROUTER_API_KEY = '你的密钥'
$env:OPENAI_API_KEY = '你的密钥'
.\.venv\Scripts\python.exe -m freefall.cli doctor
~~~

安装脚本不会加载 `.env`、修改系统代理或写入 API 密钥。
如果用自定义包源/代理，请在当前进程配置 `PIP_INDEX_URL`、`HTTPS_PROXY` 等。

## PTT、语音输出与 Live

PTT 按住录音、松开提交 STT，与桌面的持续会话共用任务状态。实时语音（Live）使用设置中的
实时 provider，把麦克风 PCM 送往实时会话，并处理返回的音频/文字/工具事件。
Live 需要相应 provider、模型及密钥，离线 Demo 冒烟不验证云端服务。

音频使用 24 kHz、mono、PCM16 的 sounddevice RawInputStream/RawOutputStream 路径，
不依赖 numpy；便携包默认带 PortAudio。系统 TTS 使用 SAPI 和 Windows 已安装语音，
可选 OpenAI 云端 TTS 需要对应配置与密钥；音色可从安装的 SAPI 语音或 OpenAI 音色中选择，
语速可调。缺少系统语音、没有音频设备、设备独占或隐私设置禁用
会报告实际错误；打包成功不代表该机器的麦克风/扬声器或每个云端 provider 已可用。

可在 Windows 设置中允许桌面应用使用麦克风；某些远程/服务会话没有可打开的音频设备。
中断和停止会清空待播放内容并释放设备/持有输入。

## Doctor 与离线检查

~~~powershell
.\.venv\Scripts\python.exe -m freefall.cli doctor
.\.venv\Scripts\python.exe -m freefall.cli run --dry-run --provider fake:demo --decider local --text "show me a dry run"
~~~

Windows doctor 实际检查可见 window station 和 input desktop、显示器枚举、MSS 内存中的
1×1 像素抓取、监听键鼠钩子安装/卸载，以及麦克风隐私策略、默认设备、24 kHz mono PCM16
格式和未启动的 RawInputStream 打开/关闭。它不保存屏幕、不读取录音样本、不注入鼠标或键盘事件。
SendInput 只验证 API 加载，目标窗口可操作性明确显示为 limited，不能用 doctor 推断实际注入成功。

锁屏、安全桌面、服务 session 或进程不在当前 input desktop 时，显示/采集/输入能力会标成
MISSING；它不会仅因模块导入成功就把屏幕或麦克风标成可用。
麦克风隐私 registry 无明确值时报告 unknown，并另行报告实际设备打开结果。
模型、密钥与本地服务检查继续使用已有 doctor 行为；输出中不打印密钥内容。

## 测试和便携构建

~~~powershell
.\scripts\install.ps1 -Dev
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider
.\scripts\build-windows.ps1
~~~

构建脚本只使用项目 `.venv`，安装 `windows/build-requirements.txt` 的固定构建依赖和
`.[voice]`，执行测试后运行 PyInstaller。需跳过已独立执行的 Python 测试时可用 `-SkipTests`；
它仍强制运行真正的 EXE 门禁：

1. `FreefallWorker.exe --package-probe REPORT` 加载 PortAudio、UIA x64 DLL、COM、SAPI；检查 numpy
   不在包内/未被加载，报告 RawStream 音频设备实际可用性。
2. 隐藏启动 `Freefall.exe --self-test REPORT`，检查 UI 创建、托盘和 overlay；失败或超时即失败。
3. 对真实 `FreefallWorker.exe` 发送 JSON-lines，使用离线 Demo 完成两轮任务，核验同一 v1 Session
   的 ready、protocol/task.updated、完成状态与 shutdown exit 0。麦克风、TTS 和真实输入均关闭。

只有全部门禁成功才创建 ZIP 和 SHA256 文件。GUI/worker 冒烟需要一个可用的交互桌面；
无桌面 runner 会留下失败报告，不能将跳过启动算作通过。音频设备缺失会作为探测结果记录，
原生库加载失败则阻止发布。

产物在 `dist\`：

- `Freefall\Freefall.exe`、`Freefall\FreefallWorker.exe` 和共享 `_internal`；
- `Freefall-Windows-x64.zip` 及 `Freefall-Windows-x64.zip.sha256`；
- `Windows-build.json`、`Windows-smoke.json`、`Windows-smoke-native.json`、`Windows-smoke-gui.json`；
- `Windows-*.log` 保存解释器、依赖、构建、测试与门禁的实际命令输出/退出码。

重跑已有便携目录的门禁：

~~~powershell
.\.venv\Scripts\python.exe scripts\windows-smoke.py --bundle dist\Freefall --report dist\Windows-smoke.json
~~~

`.github/workflows/matrix.yml` 的 Windows packaging job 在 x64 Python 3.12 的 `.venv`
实际构建并运行这些门禁，上传 ZIP、checksum 和报告；失败也保留已有诊断产物。
本地生成的报告代表对应机器与对应 EXE 的结果。云端 Live/STT/TTS、所有目标 app 的 UIA、
不同 Windows 版本/缩放/权限组合仍需按实际使用环境验证。

## Model profile recovery and connection status

The desktop keeps model profiles in `desktop-models.json` beside the desktop preferences. Each profile stores its display name, provider specification, enabled state, and optional default selection. API keys remain in Windows Credential Manager.

The Workspace model selector switches among enabled profiles and persists the selected provider. Settings provides add, edit, connection test, default, enable or disable, and delete actions. Select a profile to use its management actions. Double-click it, press Enter, or press F2 to edit it. The status column marks the active and default profiles.

The profile editor uses separate provider and model ID fields. Choose a supported provider and enter the model ID supplied by that provider. ChatGPT and Codex accept a blank model ID. Alt+N, Alt+V, and Alt+M move focus to the name, provider, and model ID fields. Enter in the name or model ID field saves the profile, and Escape closes the editor. The profile action buttons wrap to two rows, and the profile description and status wrap to the available Settings width. The window can be resized down to 760 by 640 Tk pixels, and profile-tree row height follows Tk's display scaling.

The Settings page scrolls vertically when its contents extend beyond the window. Editing a profile keeps its enabled state and keeps it as the default when its name changes. Disabling or deleting the active profile selects the enabled default, then the first enabled profile, and uses `fake:demo` when no enabled profile remains.

A connection test sends one short streaming request and reports provider errors in the status line. The test stops after 15 seconds so an unavailable network or local server returns control to the desktop. A malformed profile file leaves the application usable and shows a recovery message. Add a profile in Settings to replace the invalid file.
