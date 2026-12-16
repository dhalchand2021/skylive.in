# Freefall 的 Windows 安装与使用

本文说明如何在此仓库的 Windows 环境中安装 Python brain、创建当前用户的开始菜单快捷方式、配置模型密钥，以及运行测试和卸载快捷方式。这些脚本不需要管理员权限，也不会自动写入你的 API 密钥。

## 环境要求

- Windows 10 或 Windows 11，PowerShell 5.1 或 PowerShell 7。
- Python 3.11 或更高版本，从 [python.org](https://www.python.org/downloads/windows/) 安装时启用 **Python Launcher**，确保命令行能找到 `py.exe`。
- 如果使用代理或私有包源，请先在当前 PowerShell 中设置好 `HTTPS_PROXY`、`PIP_INDEX_URL` 等变量，再运行安装脚本。

安装脚本通过 `py.exe` 选择 Python，而不是直接调用 `python`。默认使用 `py -3`（已安装的最新 Python 3）并检查版本必须不小于 3.11；也可以用 `-PythonVersion` 指定其他版本，例如 `-PythonVersion 3.12`。

## 安装

在仓库根目录打开 PowerShell：

```powershell
cd D:\easytool\muse
.\scripts\install.ps1
```

如果本机执行策略阻止脚本运行，可以只对该次进程绕过策略，不必修改系统策略：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

安装脚本会执行以下步骤：

1. 用 `py.exe` 选择 Python 3.11+，选择失败时直接报错并给出安装说明。
2. 在仓库根目录创建 `.venv`，或复用其中可运行且版本为 3.11+ 的解释器。已有 `.venv` 如果缺少 `python.exe` 或 `pythonw.exe`、解释器无法启动或版本低于 3.11，安装脚本会停止并提示你保留或重命名该目录后重试；脚本不会自动删除或重建已有环境。
3. 在该 `.venv` 中执行 `pip install -e .`，以可编辑模式安装当前仓库。
4. 在当前用户的开始菜单 Programs 目录创建 `Freefall.lnk`，通常位于：

   ```text
   %APPDATA%\Microsoft\Windows\Start Menu\Programs\Freefall.lnk
   ```

   快捷方式的目标是：

   ```text
   <仓库>\.venv\Scripts\pythonw.exe -m freefall.windows_app
   ```

   工作目录设为仓库根目录。使用 `pythonw.exe` 可以避免启动图形程序时弹出控制台窗口。

开发或运行测试时可以同时安装 `[dev]` 依赖（包括 pytest）：

```powershell
.\scripts\install.ps1 -Dev
```

可选参数：

```powershell
.\scripts\install.ps1 -PythonVersion 3.12   # 指定 py.exe 的版本选择器
.\scripts\install.ps1 -Dev                  # 安装开发依赖（pytest）
.\scripts\install.ps1 -Voice                # 安装麦克风/语音识别依赖
.\scripts\install.ps1 -NoShortcut           # 不创建开始菜单快捷方式
```

### Windows 图形入口约定

当前仓库的 `pyproject.toml` 没有定义桌面 GUI 的 console script，安装脚本约定 Windows 图形入口始终通过下面的命令运行：

```powershell
.\.venv\Scripts\python.exe -m freefall.windows_app
```

仓库当前由 `src/freefall/windows_app.py` 提供该入口；如果后续迁移调整位置，仍需提供以下任一可由 `python -m freefall.windows_app` 调用的形式，并确保作为模块运行时启动界面并保持消息循环：

- `src/freefall/windows_app.py`，其中包含 `if __name__ == "__main__":` 启动逻辑；或
- `src/freefall/windows_app/` 包，其中包含 `__main__.py`。

安装脚本会检查 `freefall.windows_app` 是否可导入，并验证 Tkinter、桌面 worker、托盘/快捷键模块和 Credential Manager 模块能否加载。任一检查失败时安装会停止，不会创建一个指向不可用入口的快捷方式。调试时请在 PowerShell 中直接运行上面的 `python.exe -m freefall.windows_app` 命令，以及时看到错误输出。

## 启动与基本检查

从开始菜单搜索 **Freefall** 并点击快捷方式即可启动 `freefall.windows_app` 桌面应用。窗口默认选择 dry-run，可输入任务、选择 planner 和 safety checker、指定显示器、停止当前任务，并在高风险操作执行前确认；只有勾选允许 live 的选项并确认后，下一次任务才会请求真实输入。保存模型选择时只把模型名称写入 `%APPDATA%\Freefall\desktop.json`，不会写入 API 密钥。

### 托盘、全局快捷键与模型密钥

桌面应用启动后会尝试在通知区域显示托盘图标，并注册默认全局快捷键 **Ctrl+Alt+Space** 来重新显示主窗口。单击或双击托盘图标也会显示窗口；右键菜单提供 **Show Freefall**、**Stop task** 和 **Quit**。主窗口的关闭按钮会把应用隐藏到托盘；若托盘不可用，关闭窗口会结束应用。快捷键若被其他程序占用，应用状态会报告注册问题。

在 **Saved API key** 中选择 provider、输入密钥并点 **Save key**，密钥会保存到当前 Windows 用户的 Credential Manager；**Forget key** 会删除所选 provider 的已保存密钥。桌面设置文件只保存 planner 和 safety checker 的选择。运行任务时，桌面应用会把对应的已保存密钥提供给任务进程；密钥不会写入 `freefall.toml` 或 `desktop.json`。也可以继续使用上一节中的环境变量配置。

### 麦克风输入

麦克风输入需要安装语音依赖，并为所选语音识别 provider 配置 STT 密钥：

```powershell
.\scripts\install.ps1 -Voice
```

在桌面窗口中勾选 **Use microphone** 后启动任务。该选项使用语音识别把麦克风输入作为任务内容；基础安装不包含语音依赖。

命令行可执行其他入口：

```powershell
# 查看命令帮助和版本
.\.venv\Scripts\python.exe -m freefall.cli --help
.\.venv\Scripts\python.exe -m freefall.cli --version

# 检查显示器、权限、已配置的密钥变量名和本地模型服务
.\.venv\Scripts\python.exe -m freefall.cli doctor
```

`doctor` 只显示密钥环境变量的名称或是否缺失，不会打印密钥值；它不会注入鼠标或键盘输入。

## 环境变量与模型密钥

Freefall 在调用模型时从环境变量读取密钥，不会把密钥写入 `freefall.toml`。`.env.example` 列出了常用变量名，但这些安装脚本不会自动加载 `.env` 文件。常用密钥变量包括：

- `OPENAI_API_KEY`
- `ANTHROPIC_API_KEY`
- `GEMINI_API_KEY`
- `OPENROUTER_API_KEY`
- 可选的 `OPENAI_COMPATIBLE_API_KEY`、`TYPESAFE_API_KEY` 等

只在当前 PowerShell 会话中设置：

```powershell
$env:OPENROUTER_API_KEY = '你的密钥'
$env:OPENAI_API_KEY = '你的密钥'
.\.venv\Scripts\python.exe -m freefall.cli doctor
```

让当前 Windows 用户持久保存到用户环境变量：

```powershell
[Environment]::SetEnvironmentVariable('OPENROUTER_API_KEY', '你的密钥', 'User')
[Environment]::SetEnvironmentVariable('OPENAI_API_KEY', '你的密钥', 'User')
```

修改用户环境变量后，已经打开的 PowerShell 和资源管理器不会自动获得新值。重新打开终端后命令行生效；从开始菜单启动图形程序前，可能需要注销并重新登录，或重启 `explorer.exe`，让资源管理器把新环境传给快捷方式启动的进程。

也可以使用配置覆盖变量，例如 `FREEFALL_PROVIDER`、`FREEFALL_DECIDER`，或通过 `--key-env` 指定其他环境变量名。不要把真实密钥提交到仓库或写入快捷方式。

## dry-run 与 live

`freefall run` 默认处于 **dry-run**：它可以在真实屏幕上规划步骤并打印将要执行的命令，但不会注入鼠标或键盘事件。没有密钥时可以使用离线 Demo：

```powershell
.\.venv\Scripts\python.exe -m freefall.cli run --dry-run --provider fake:demo --decider local --text "show me a dry run"
```

使用真实模型、但仍只做 dry-run 时，先在当前会话设置对应密钥，再例如：

```powershell
.\.venv\Scripts\python.exe -m freefall.cli run --dry-run --text "打开下载文件夹" --provider openrouter:anthropic/claude-haiku-5.5 --decider openai:gpt-6-luna
```

**live** 模式会向当前 Windows 桌面发送真实的鼠标和键盘输入，必须显式传入 `--live`：

```powershell
.\.venv\Scripts\python.exe -m freefall.cli run --live --text "打开下载文件夹" --provider openrouter:anthropic/claude-haiku-5.5 --decider openai:gpt-6-luna
```

`--live` 默认要求你在终端输入确认；只有在明确理解后果的自动化场景中才使用 `--yes-live`。Windows 的 live 模式需要低级键鼠钩子：在 1 秒内连续按两次 **Esc** 可以急停，真实用户输入也会中断任务。安装的钩子不可用时，live 模式会拒绝启动，不会绕过监控继续注入输入。脚本化 Demo 模型只用于 dry-run，不能用于 live。

## 运行测试

先安装开发依赖，再运行测试脚本：

```powershell
.\scripts\install.ps1 -Dev
.\scripts\test.ps1
```

`scripts/test.ps1` 使用 `.venv` 中的 Python 依次执行：

```text
python -m pytest
python -m freefall.cli doctor
```

脚本会依次运行 `pytest` 和 `doctor`，即使 `pytest` 失败也会继续执行 `doctor` 以显示环境诊断。任意一步返回非零时，脚本会返回该失败步骤的退出码；`doctor` 输出的修复建议仍需按提示逐项处理。

## 卸载

```powershell
.\scripts\uninstall.ps1
```

卸载脚本只删除当前用户开始菜单中的 `Freefall.lnk`，重复运行也是安全的。它不会删除：

- 仓库目录和本地代码修改；
- `.venv` 虚拟环境；
- `%APPDATA%\Freefall`、`%LOCALAPPDATA%\Freefall`、用户目录下的 `.freefall` 或 `.config\freefall` 等配置和数据；
- 你在 PowerShell 或系统环境变量中配置的 API 密钥。

如果确实要清理项目依赖，可在确认没有其他用途后自行删除仓库内的 `.venv`；这属于手动清理，不在卸载脚本范围内。

## 构建与运行便携版 EXE

在 Windows 仓库检出中安装开发依赖并构建：

```powershell
.\scripts\install.ps1 -Dev
.\scripts\build-windows.ps1
```

构建脚本默认先运行 Python 测试，再使用固定版本的 PyInstaller 生成便携目录。只有在已单独完成验证、明确需要跳过构建前测试时才传入 `-SkipTests`：

```powershell
.\scripts\build-windows.ps1 -SkipTests
```

成功后会生成 `dist\Freefall\` 目录和 `dist\Freefall-Windows-x64.zip`。解压整个 ZIP 后运行 `Freefall\Freefall.exe`（或解压目录中的 `Freefall.exe`）启动桌面应用。此构建是 onedir 包；`FreefallWorker.exe` 和 `_internal` 目录也必须与 `Freefall.exe` 一起保留，不能只复制主 EXE。

若要添加当前用户的开始菜单快捷方式，可在解压后的 `Freefall` 目录中运行：

```powershell
.\Install.ps1
```

快捷方式指向该目录中的 `Freefall.exe`，因此安装后要保持该目录在原位置。运行同目录的 `Uninstall.ps1` 只会移除指向这份便携版的快捷方式；它会保留用户设置、任务数据和 Credential Manager 中的密钥。源码仓库安装使用 `scripts\uninstall.ps1`，两者不要混用。

## 当前 Windows 功能范围

当前 Windows 版本提供 Python brain、CLI 和 Tkinter 桌面应用，已经覆盖：

- 通过 `py` 脚本管理独立的 `.venv` 和本地可编辑安装，并提供 `freefall.windows_app` 桌面入口；
- 主窗口的任务运行、planner/safety checker 选择、dry-run/live 控制和高风险操作确认；
- 通知区域托盘菜单、Ctrl+Alt+Space 全局显示快捷键和优雅停止；
- 通过 Windows Credential Manager 保存和删除 provider 密钥；可选的麦克风语音识别输入；
- 显示器枚举、基于 MSS 的整屏截图，以及通过 `SendInput` 注入鼠标和键盘输入；
- Windows 低级键鼠钩子，支持 Esc 两次急停和真实用户输入中断；
- `doctor`、dry-run Demo、live 显式确认、provider/model 配置和环境变量密钥；
- 本地 brain WebSocket 服务、MCP stdio 入口、Python 测试套件，以及通过 PyInstaller 构建的便携桌面包。

目前的限制和边界：

- Windows 桌面应用不是 macOS SwiftUI 菜单栏应用的功能等价版本；Windows 提供托盘和全局显示快捷键，麦克风支持语音识别输入，不包含语音输出/TTS。
- 开始菜单快捷方式依赖可运行的 `python -m freefall.windows_app` 入口；仓库当前入口位于 `src/freefall/windows_app.py`，后续调整入口位置时需要保留模块或包入口。
- Windows 的整屏截图和输入注入受桌面会话权限影响。受 UIPI 保护的高完整性级别窗口通常不能接收普通权限进程的 `SendInput` 输入；遇到这类窗口时应使用对应的权限级别运行，或把它们排除在任务之外。
- Python CLI 在 Windows 上不使用 macOS 的辅助功能元素链，Background/Private 等完整图形模式仍以 Windows 客户端和 `freefall.windows_app` 的后续集成为准。
- 当前仓库尚未提供 Windows MSI/MSIX 安装包、代码签名或系统级服务；这里的安装是当前用户范围内的源码仓库安装。
