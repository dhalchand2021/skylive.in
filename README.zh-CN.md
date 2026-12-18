<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/freefall-logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/freefall-logo-light.png">
    <img src="assets/freefall-logo-light.png" alt="Freefall" width="320">
  </picture>
</h1>

<p align="center">
  <a href="https://github.com/walidboulanouar/freefall/actions/workflows/ci.yml"><img src="https://github.com/walidboulanouar/freefall/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/macOS-14%2B-black?logo=apple" alt="macOS 14 或更高版本">
</p>

<p align="center"><a href="README.md">English</a> · <b>简体中文</b></p>

<p align="center"><b>OpenAI Skydive 的头号开源替代品。你动口，它动手。</b></p>

<p align="center">
  <img src="assets/freefall-hook-talk-small.gif" alt="Freefall 在行动：你说出想做的事，Freefall 小助手就飞到屏幕上的正确位置并完成它。" width="420">
</p>

Freefall 是 macOS 上的语音与屏幕智能体，可使用任意模型：OpenAI、Anthropic、Google Gemini、OpenRouter，或运行在你自己电脑上的模型。它持续传输你的屏幕和语音，在你还没说完时就开始动手，并把快速判断交给一个快速的决策模型，让大模型只负责规划。

## 简体中文界面（社区汉化）

本仓库是 [walidboulanouar/freefall](https://github.com/walidboulanouar/freefall) 的非官方社区汉化分支；本文档是 [README.md](README.md) 的中文译本。macOS 应用的界面提供 English 和 简体中文 两种语言，可在 **设置 → 通用 → 界面语言** 切换，立即生效并在下次启动时保留。默认英文；缺少译文的条目回退为英文。该设置只影响应用自身的界面（菜单、设置、引导、气泡等），不影响语音识别语言（**设置 → 语音 → 语音转文字**），brain 生成的回复仍按其原文显示。

## 安装

需要 Apple 芯片 Mac 和 macOS 14 或更高版本；不支持 Intel Mac（[见下文](#intel-mac)）。Windows 和 Linux 为预览版：Windows MSI（尚未签名）和 Linux AppImage 在 [releases 页面](https://github.com/walidboulanouar/freefall/releases)。

<p>
  <a href="https://github.com/walidboulanouar/freefall/releases/latest/download/Freefall-macOS.dmg"><img src="https://img.shields.io/badge/Download-Freefall%20for%20macOS-black?style=for-the-badge&logo=apple" alt="下载 Freefall for macOS（DMG）"></a>
</p>

<p align="center">
  <sub>特别感谢</sub><br>
  <a href="https://looot.ai/?utm_source=freefall&utm_medium=readme&utm_campaign=sponsor&utm_content=readme-top">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="assets/sponsors/looot-banner-dark.png">
      <source media="(prefers-color-scheme: light)" srcset="assets/sponsors/looot-banner-light.png">
      <img src="assets/sponsors/looot-banner-light.png" width="640" alt="looot：给你的智能体一个钱包。4,500+ API 可用，注册即送 $2。">
    </picture>
  </a><br>
  <a href="https://github.com/loootai/looot">在 GitHub 上为 looot 点星</a>
</p>

在终端里一行（安装前会校验 SHA-256，不需要 sudo）：

```bash
curl -fsSL https://walidboulanouar.github.io/freefall/install.sh | sh
```

Homebrew 尚未发布。请使用上面的一行安装脚本或 DMG。

从源码安装（需要 Command Line Tools，即 `xcode-select --install`，不需要 Xcode；还需要 Python 3.11+ 或 [uv](https://docs.astral.sh/uv/)）：

```bash
git clone https://github.com/walidboulanouar/freefall && cd freefall
make app                      # 一条命令：.venv 中的 Python brain + Freefall.app
open app/build/Freefall.app
```

**首次打开 DMG。** Freefall 尚未使用 Apple Developer ID 签名，因此 macOS 会拦截首次打开：

1. 把 Freefall 拖到“应用程序”并打开一次。macOS 会提示无法验证它。
2. 打开“系统设置”>“隐私与安全性”，点按 **仍要打开**（macOS 14 上也可以右键点按应用并选择 **打开**）。

只需一次。一行安装脚本会跳过这一步：它先按发行版的 `SHA256SUMS` 校验下载，再清除 Freefall.app 的隔离标记。

应用会自行启动自己的 brain。你还没选任何模型时，第一页的 **先看它工作** 会把 “scroll down” 当作一次演练来执行：不用模型、密钥或权限，不采集任何内容，也不会有任何东西离开你的 Mac。随后引导会请你授予三项权限，让你选择模型并粘贴密钥（保存在登录钥匙串中），告诉你它会发送什么以及发给谁（见[什么会离开你的电脑](#什么会离开你的电脑)），然后运行一次 **演练（dry run）**：Freefall 在你真实的屏幕上规划步骤并显示它会在哪里操作，但不会点击任何东西。还没有密钥？选 **Demo**——一个不需要密钥和网络的脚本化模型。

### 让 AI 智能体帮你安装

你可以让 AI 编程智能体来安装 Freefall。智能体能下载并构建它；但 macOS 权限只有你能授予，而且必须授予 **Freefall** 本身，而不是智能体所在的终端或编辑器。给 Terminal、iTerm、Ghostty、Cursor 或 VS Code 的权限，对 Freefall.app 无效。

给智能体的步骤：

```bash
curl -fsSL https://walidboulanouar.github.io/freefall/install.sh | sh      # 校验 SHA-256、安装 Freefall.app 并打开
# 或从源码安装：
git clone https://github.com/walidboulanouar/freefall && cd freefall && make app && open app/build/Freefall.app
```

给用户的步骤（在打开的 Freefall 窗口中进行）：

1. 选一个模型并粘贴密钥，或选 **Demo**（无需密钥）或 **Local**（这台 Mac 上的 Ollama）。
2. 阅读会发送什么、发给谁，然后同意。
3. 在“系统设置”>“隐私与安全性”>“屏幕与系统音频录制”中打开 **Freefall**，然后是“辅助功能”（macOS 27.3 及以后此页名为“系统与 App 保护覆盖”），然后是“麦克风”。录制屏幕权限打开后，选择 **退出并重新打开**。
4. 按住说话快捷键（默认 ⌃Space）说话，或点击菜单栏图标并输入。

然后让智能体检查 Freefall.app 自身还缺少什么：

```bash
cat ~/Library/Application\ Support/Freefall/readiness.json   # 就绪时 problems 列表为空
make doctor                                                  # 仅限源码检出目录
```

应用会在打开时以及每次请求时写入 `readiness.json`（权限、模型密钥是否已保存、说话快捷键；绝不包含密钥或你的文字）。在 `make doctor` 中，真正要看的是 **Freefall.app's own permissions** 这一节；顶部的权限属于终端，只对在那里运行的 `freefall run` 有用。如果请求什么都没做，答案卡片会指出缺少哪项权限以及在哪里打开它。

**Linux x86_64 预览。** 一行安装脚本会把 AppImage 放到 `~/.local/bin/freefall`。不带参数运行它会检查连接然后退出。对于下载的 AppImage，先运行 `chmod +x Freefall-linux-x86_64.AppImage`，并把下文的 `freefall` 换成 `./Freefall-linux-x86_64.AppImage`。

想用模拟屏幕试离线 demo，请开两个终端。先确保没有其他 Freefall brain 在运行。

1. 在第一个终端运行 `freefall brain --provider fake:demo --decider local`。等待 `brain listening`，并确认它显示 `provider=fake:demo`。
2. 在第二个终端运行 `freefall client --fake --mode dry-run --text hi`。应看到 `ok=true` 和一条演练消息。`--fake` 标志会模拟桌面。第一条命令选择了离线模型。
3. 在第一个终端按 Ctrl+C 停掉 brain。

**Python CLI。** 安装好 Python CLI 后，运行 `freefall run --provider fake:demo --decider local --text hi`。如果 demo 通常要点击的位置落在截图之外，它会改用中心点。

只在终端使用，不用应用：

```bash
make demo                     # 脚本化演练，无需密钥
make doctor                   # 用通俗的话说明缺什么、怎么修
```

要测试提供商的访问，运行 `freefall doctor --ping`。这会给每个受支持、且有密钥的提供商发送一条短文本请求，可能产生费用。它会为匹配的文本提供商使用你配置的模型，其余使用默认模型。只测一个模型，请用 `freefall doctor --ping --ping-spec gemini:YOUR_MODEL_ID`。如果 ping 在 20 个 token 内没有返回文本，就无法判断模型是否可用，会显示为检查失败。

## 工作原理

<p align="center">
  <img src="assets/freefall-feature-how-it-works.png" alt="Freefall 如何工作：屏幕流和语音送入规划模型，它每行写一条命令；快速的决策模型回答简短的问题；每行都经过安全门并交给本机执行器；新的帧再流回来。连按两下 Esc 停止一切；触碰鼠标或键盘会暂停它。">
</p>

```mermaid
flowchart LR
    S[屏幕流<br/>按变化触发，带时间戳] --> P
    V[语音<br/>部分转写] --> D
    D{决策模型<br/>是对我说的吗？完成了吗？有风险吗？} --> P
    P[规划模型<br/>每行一条命令] -->|每写完一行就发送| G
    D --> G
    G[安全门<br/>规则、风险、确认] --> E[执行器<br/>鼠标和键盘]
    E --> M[你的 Mac]
    M -->|新帧| S
    U[你：按两下 Esc，<br/>鼠标或键盘] -.->|停止或暂停| E
```

## 功能特点

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/freefall-readme-hero-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/freefall-readme-hero-light.png">
    <img src="assets/freefall-readme-hero-light.png" alt="你动口，它动手。一句“在通讯录里找 Jev”，Freefall 光标就移动到 Mac 上通讯录应用的搜索框。">
  </picture>
</p>

- **原生 macOS 应用。** 菜单栏应用，支持按住说话（按住说话快捷键，默认 ⌃Space）、显示即将在何处操作的屏幕小助手，以及四种输入模式：演练、后台（在另一个应用内操作，指针保持原位）、驾驶（Drive）和引导（Guide，只解释、指示和绘制，从不操作）。见 [macOS 应用](#macos-应用)。
- **口头回复，默认关闭。** 回答以文字显示在屏幕上。打开“朗读回复”（设置 > 语音）后，每个回答一到达就会在你的 Mac 上朗读，无需密钥和网络。OpenAI 语音是可选项。说话快捷键（默认 ⌃Space）或 Esc 会立刻制止它。
- **任意模型。** 一个 `vendor:model` 字符串就能选择规划模型：OpenAI、Anthropic、Gemini、OpenRouter、Ollama、LM Studio、vLLM 或任何兼容 OpenAI 的服务器。也可以用你已经登录的 Codex CLI 使用 ChatGPT 方案，无需 API 密钥。没有厂商 SDK；每个适配器都是轻量的 HTTP 客户端。
- **连续屏幕。** 基于 ScreenCaptureKit 的采集，只发送变化的帧，缩小并带时间戳。支持 Retina 和多显示器。可用 `--exclude-app <bundle id>` 让采集忽略某个应用。
- **语音输入。** 实时麦克风或 WAV 文件。说话时检查部分转写，请求一旦完整就立刻开始。
- **语音留在你的 Mac 上。** `--stt whisper-local`（设置 > 语音 > “语音留在这台 Mac 上”）会在 127.0.0.1 的本地 Whisper 服务器上把语音转成文字；其他主机、重定向和代理都会被拒绝。见[语音留在这台 Mac 上](#语音留在这台-mac-上)。
- **说你的语言。** `--stt-language es`（或 fr、de、pt-BR、ar、hi、zh、ja、ko、ru……）会传给语音转文字，并告诉规划模型如何理解你；命令仍是英文。
- **即时命令，无需模型。** “scroll down”“next tab”“zoom in”“press cmd+t”“click”“type hello”“open Safari”，以及滚动后的 “again” 或 “a little more”，会在约一毫秒内执行，不调用模型、不需要密钥，并经过与其他操作相同的安全门和模式。其他内容交给模型。见[命令语法](#命令语法)。
- **命令边生成边执行。** 规划模型每行写一条命令（`click`、`type`、`press`、`drag`、`scroll`……），每行一写完就立即执行。
- **快速决策模型。** 有界问题（这话是对我说的吗、这步完成了吗、这操作有风险吗、计划过时了吗）交给带类型的决策后端：OpenAI Decisions、任意提供商的结构化输出、TypeSafe，或离线启发式。
- **实时与计算机使用模型。** 支持的提供商包括 OpenAI Realtime、Gemini Live 和 Gemini Computer Use。
- **实时模式（预览）。** 永远在线的语音与屏幕会话：一个实时模型一边听你说话，一边看屏幕，并在你说话时通过工具操作。见[实时模式](#实时模式预览)。
- **六个时钟。** 每次操作都会把观察、传输、推理、派发、应用响应和反馈时间记录到本地 JSONL。`freefall replay` 打印表格；`freefall bench` 测量采集和提供商延迟。
- **MCP 服务器。** `freefall mcp` 让其他智能体（Claude Code、Codex、Cursor）通过同一道安全门看屏幕、启动任务、发送命令。见[从其他智能体调用](#从其他智能体调用mcp)。
- **Brain 服务器。** `freefall serve` 在本地 WebSocket 后面运行规划模型、决策模型、安全门和任务列表。macOS 应用向它发送帧和音频。
- **不挡你的路。** 应用默认在后台模式操作，只在发送、删除、付款或输入密码前要求确认。连按两下 Esc 停止一切。除非你传 `--live`，命令行保持演练。见[安全](#安全)。

## 命令行

`make app`（或跳过应用的 `make brain-only`）会把 `freefall` 命令装到 `.venv` 里。手动安装：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"            # 麦克风需加 ,voice：".[dev,voice]"
```

仅用命令行时，请给运行命令的终端授予“屏幕录制”“辅助功能”和“输入监控”权限（Mac 应用则需要授予 Freefall 自身），然后检查环境。`doctor` 会显示终端和 Freefall.app 各自的权限、它能看见哪些 API 密钥（只显示名字，绝不显示值）、选中的模型及其密钥是否可用（此处和 app 中），以及哪些模型可以应答；然后用通俗的话列出要修复什么，并给出需要打开的系统设置页：

```bash
freefall doctor
```

在真实屏幕上演练。它会打印将要执行的命令及造成的系统事件，不注入任何操作：

```bash
export OPENROUTER_API_KEY=...       # 决策模型还需要 OPENAI_API_KEY
freefall run --dry-run --text "search for Jev in the browser" \
  --provider openrouter:anthropic/claude-haiku-5.5 --decider openai:gpt-6-luna
```

演练看起来没问题后，切换到实时。Freefall 会先要求你确认。在一秒内按两下 **Esc** 可停止一切；触碰鼠标或键盘会暂停智能体。

```bash
freefall run --live --text "search for Jev in the browser" \
  --provider openrouter:anthropic/claude-haiku-5.5 --decider openai:gpt-6-luna
```

用说话代替输入：

```bash
freefall run --voice --provider gemini:gemini-3.1-flash-lite           # 麦克风
freefall run --voice-file hello.wav --provider gemini:gemini-3.1-flash-lite
freefall run --voice-file hola.wav --stt whisper-local --stt-language es   # 语音留在这台 Mac（见下文）
freefall replay runs/                                                  # 上一次运行的时间表
```

### 语音留在这台 Mac 上

`--stt whisper-local`（应用里：设置 > 语音 > “语音留在这台 Mac 上”）会在本机的 Whisper 服务器上把语音转成文字。Freefall 只会把音频发送到字面上的回环地址（127.0.0.1 或 ::1），绝不跟随重定向，此次调用忽略代理设置，也不发送密钥。开启期间会拒绝实时模式，因为实时模式会把麦克风音频流给它的模型。你的请求文字仍会发送到你选择的模型。不内置任何模型；请先安装服务器（已用 whisper.cpp v1.9.5，commit `d1be6fde11ac6e0407606b4e42fe72d34add8037` 测试）：

```bash
git clone --depth 1 --branch v1.9.5 https://github.com/ggml-org/whisper.cpp
cmake -S whisper.cpp -B whisper.cpp/build -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_SERVER=ON -DWHISPER_SDL2=OFF -DWHISPER_CURL=OFF
cmake --build whisper.cpp/build -j 8 --target whisper-server
curl -L --fail -o whisper.cpp/models/ggml-base.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin
shasum -a 256 whisper.cpp/models/ggml-base.bin   # 60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe
whisper.cpp/build/bin/whisper-server --host 127.0.0.1 --port 8178 \
  --inference-path /v1/audio/transcriptions -l auto -m whisper.cpp/models/ggml-base.bin
freefall doctor --stt whisper-local --stt-language es   # 本地服务器有应答吗？
```

其他语言请用多语言模型（不是 `.en`），并用 `-l auto`（服务器默认是英语）。换端口：`FREEFALL_WHISPER_LOCAL_BASE_URL=http://127.0.0.1:PORT/v1`。`--stt-language` 接受 ISO 639-1 代码（`es`、`fr`、`de`、`pt-BR`、`ar`、`hi`、`zh`、`ja`、`ko`、`ru`……）。

按应用备注是模型只在某一个应用中遵循的指示。只有当该应用是目标应用或位于前台时，它才会随请求发送，绝不为其他应用发送，也绝不会关闭确认。最多 10 个应用，每个 5 条备注；保存在 `~/.freefall/app-notes.json`。在应用中：设置 > 隐私 > 单个应用的备注；它列出的应用名是你的 Mac 给出的名称（所以在法语 Mac 上 Mail 会显示为 Courrier）。在配置中设置 `app_notes = false` 可完全不发送它们：

```bash
freefall notes add Mail "Sign emails with 'Best, Sam'"
freefall notes                                                         # 列出它们
freefall notes remove Mail                                             # 或：freefall notes clear
```

## 实时模式（预览）

实时模式会保持连接一个实时多模态模型：它持续听你说话，一边看屏幕的变化（你说话时约每秒一帧，闲置时更少），一边在你还在说话时就通过工具调用操作。它与 `--live` 标志不同，后者只是关闭演练。

- **工具。** `act` 运行命令行；`find` 先从目标应用的无障碍树中解析描述的目标，找不到再回退到 grounding 模型；`check` 问决策模型某件事是否已完成；`say` 在气泡中显示文字；`task` 把更长的多步工作交给常规规划模型。
- **相同的安全。** 每个操作都经过与 Freefall 其他部分相同的安全门：发送、删除、支付和凭据需要确认，还有演练、后台和驾驶模式，以及按两下 Esc。原始坐标只在 `find` 返回的结果附近才被接受。
- **隐私。** 实时模式开启时会把你的语音和整个屏幕流给实时模型。在私有模式下只采集和读取你选的应用：无障碍查询只读该应用，窗口之外的一切都会在帧中遮掉。两种模式都绝不读取密码框的值。
- **提供商。** `freefall.toml` 中的 `live_provider`：`gemini-live:<model>`（默认）或 `openai-realtime:<model>`。`qwen:<model>`（Qwen Omni 实时）是实验性且未经验证的：命令行可以用，应用从不会提供。`fake:fixture` 用于离线测试。

在应用的气泡里用 **实时** 打开，或以无头方式运行 `app/build/freefall-client connect --target-app FixtureApp --mode background --live`。无头客户端不发送麦克风音频：实时模式看得到屏幕但听不到你，所以它用于测试和基准；其可选覆盖层也从不显示“正在听”。要与实时模式对话，请使用应用。`freefall bench live` 会在 `FixtureApp` 上对比实时模式与规划器循环，报告运行次数、成功率以及中位和 p95 延迟。对第一个操作，它还会把时间拆分为采集到模型响应、模型响应到输入发出、输入发出到结果返回。加 `--clients headless,overlay` 可用应用显示的伴随覆盖层运行相同的请求。每次运行（包括失败）都会写入 `results.json`。

实时模式是预览功能。使用真实模型的结果仍在测量中，OpenAI Realtime 后端也还没有对线上 API 运行过。

## macOS 应用

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/freefall-app-popover-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/freefall-app-popover-light.png">
    <img src="assets/freefall-app-popover-light.png" alt="Freefall 菜单栏气泡：一个让 Freefall 做点什么的输入框和 Control-Space 提示，Dry-run、Background 和 Drive 模式切换，还有运行中的任务 Search for Jev，含已完成的步骤、等待 3 秒的 Press Search 步骤和 Stop 按钮。" width="360">
  </picture>
  <img src="assets/freefall-app-onboarding-light.png" alt="Freefall 引导第 4 步（共 6 步）：选择模型，有提供商菜单、模型名、把密钥粘贴进钥匙串的输入框，以及使用 Demo 模型的链接。" width="440">
</p>

Freefall for Mac 是 `app/` 中的菜单栏应用（Swift，macOS 14 或更高）。它采集屏幕，把屏幕和你的语音流给 Freefall brain，并执行 brain 的命令。只需 Command Line Tools 就能构建；不需要 Xcode。

```bash
make app                             # .venv brain + app/build/Freefall.app，ad-hoc 签名
make app-debug                       # 同上，但用更快的 debug 构建
```

每次 ad-hoc 构建都有新的签名，而 macOS 会把屏幕录制、辅助功能、输入监控和麦克风权限绑定到它，所以重新构建后这些权限会悄悄失效（系统设置里仍显示对旧版本开启）。如果经常重建，请用 `make app-stable`：它会在首次运行时在自己的钥匙串中创建自签名身份（`app/scripts/local-identity.sh`），并用它给之后的每次构建签名，这样你授予一次的权限就能保留。该身份留在你的 Mac 上，不是 Developer ID。把现有安装从 ad-hoc 切到 `make app-stable` 后，还需要最后再授予一轮权限。

当 brain URL（默认 `ws://127.0.0.1:8765/v1/session`）没有响应时，应用会用你选的模型从本文件夹的 `.venv`（或 `uv run`）启动 brain，并在退出时停止它。你在引导或设置中粘贴的密钥存在登录钥匙串里，只作为那个 brain 进程的环境变量交给它：绝不经过网络，绝不写入文件或日志。保存密钥或换模型会重启该 brain，所以粘贴的密钥立刻生效。缺什么时，气泡会告诉你要运行什么。brain 的日志在 `~/Library/Logs/Freefall/brain.log`。

要自己运行 brain（换端口、远程机器、用自己环境里的密钥），先启动它，应用会原样使用；或在设置中关闭“自动启动 brain”。应用里保存的密钥不会发给你自己启动的 brain；请在 `freefall serve` 前 export 它们：

```bash
freefall serve --provider openrouter:anthropic/claude-haiku-5.5 --decider openai:gpt-6-luna
```

**说话：按住 ⌃Space**（Control 和 Space）即可在任意应用中说话，说完松开。在有多个键盘布局的 Mac 上默认是 ⌃⇧Space（Control+Shift+Space），因为那里 macOS 用 ⌃Space 切换输入源。也可以在气泡里打字。快捷键显示在引导最后一屏、气泡输入框下方和 设置 > 快捷键 中。还没有模型密钥时，可以试试引导演练里的即时命令 “scroll down”。

如果短促的按住说话片段被转写成了错误的语言，在 brain 的 `~/.config/freefall/config.toml` 顶层加一个 ISO 639-1 语言代码（例如中文用 `zh`，法语用 `fr`）：

```toml
stt_language = "fr"
```

重启 brain 生效（如果应用帮你启动 brain，退出并重新打开应用）。对于你自己启动的 brain，也可以设置 `FREEFALL_STT_LANGUAGE=fr`。该代码会传给语音转文字（OpenAI、Groq、兼容服务器、whisper-local 或 Gemini），并告诉规划模型如何理解你；实时模式自己检测语言。留空则不设，保持自动语言检测。

Mac 本地的 Canary 模型用此设置支持英语（`en`）、法语（`fr`）、德语（`de`）和西班牙语（`es`）。设为 `auto` 或其他语言时，Canary 沿用其通常的语言偏好。本地 Parakeet 和 Whisper 仍自行检测语言。

**权限。** 引导会逐项讲解，并打开正确的系统设置页。

| 权限 | 用途 |
|---|---|
| 屏幕录制 | 给模型的帧 |
| 辅助功能 | 按下按钮、聚焦输入框和插入文字；发送输入；察觉你是否碰了鼠标或键盘 |
| 麦克风 | 按住说话，仅当按住说话快捷键（默认 ⌃Space）时打开 |
| 输入监控 | 仅当 macOS 在没有它时拒绝只监听输入的 tap |

无法开始屏幕采集时，覆盖层会说明原因。在 系统设置 > 隐私与安全性 中检查 Freefall 的屏幕录制权限；授予后退出并重新打开 Freefall，因为 macOS 只对新启动的进程应用该权限。私有模式下，选择一个应用并保持其窗口在当前桌面可见，然后重新连接。私有模式绝不退回共享整个显示器。

**四种模式。** 在气泡中选择。

<p align="center">
  <img src="assets/freefall-feature-modes.png" alt="三种模式。Dry-run 显示它会做什么，不点击任何东西。Background 在目标应用中操作，指针从不移动。Drive 使用你真实的鼠标和键盘，你一动就接手。按两下 Esc 停止一切。">
</p>

| 模式 | 做什么 | 你的指针 | 碰到鼠标或键盘时 |
|---|---|---|---|
| 演练 | 规划输入并在目标处显示小助手。不发送任何输入。 | 不动 | 当前命令停止 |
| 后台（应用默认） | 通过辅助功能在正在操作的应用中操作（按下、聚焦、插入文字），否则只向该应用发送输入。另一个应用可以一直留在前台。 | 从不移动 | 无：继续在其他应用工作即可 |
| 驾驶 | 像人一样使用真实的鼠标和键盘。需要在设置中允许“驾驶模式”。 | 会移动 | 你接手：命令停止，按住的键和按钮会被释放 |
| 引导 | 口头回答“这个怎么做？”，然后把小助手飞到正确位置并显示标签，还可以画圈、高亮或画箭头。从不点击或输入：此模式下应用拒绝所有操作命令。 | 从不移动 | 无：你就是跟着它做 |

在驾驶和演练模式下，模型还在规划时移动鼠标或打字就可以打断请求。Freefall 请求批准时，请正常使用确认提示。

在所有模式下，一秒内按两下 **Esc** 会停止一切。需要你确认的操作会显示一个带“取消”和“现在”的倒计时胶囊：

<p align="center">
  <img src="assets/freefall-app-confirm-light.png" alt="Directory 窗口上的确认胶囊：Press Search in 30 seconds，带 Cancel 和 Now 按钮，暂停的 Freefall 小助手等在 Search 按钮上。" width="600">
</p>

小助手让你一眼看出 Freefall 在做什么：

<p align="center">
  <img src="assets/freefall-app-states-dark.png" alt="Freefall 小助手的七种状态：Idle 跟随光标，Listening 显示跟随你声音的圆环，Thinking 闪烁，Working 飞行并留下轨迹，Paused 呈琥珀色且静止，Error 抖动一次并显示一条明白的消息，Done 已落地并验证。">
</p>

在后台模式下，Freefall 会在替换输入框内容之前先确认 Cmd+A 选中了整个输入框。

后台模式用包里的测试应用 `FixtureApp` 做了端到端测试：Freefall 在其搜索框输入并按下 Search，通过辅助功能读回的结果标签是 “Results for Jev”，并且最前面的应用保持不变。

脚本和 CI 可以使用同样的技术栈但没有 UI 的无头客户端：

```bash
app/build/freefall-client doctor           # 权限、显示器、键盘布局
app/build/freefall-client connect --brain ws://127.0.0.1:8765 --mode background --target-app FixtureApp
```

Swift 测试离线运行（不采集、不用麦克风、不发送输入；如果有 `.venv`，其中一个测试会在空闲的本地端口上启动 brain）：

```bash
cd app && ./scripts/test.sh                # 只有 Command Line Tools 时请用它，而不是直接跑 swift test
```

## 从其他智能体调用（MCP）

`freefall mcp` 通过 stdio 提供 MCP。HTTP 的话，用 `openssl rand -hex 32` 生成随机密钥并赋给 `FREEFALL_MCP_TOKEN`，启动 `freefall mcp --http 127.0.0.1:8766`，并在每个请求中向 `http://127.0.0.1:8766/mcp` 发送 `Authorization: Bearer <token>`。把提供商密钥放进服务器启动时的环境。如果客户端找不到 `freefall`，请用 `command -v freefall` 的完整路径。

Claude Code：

```bash
claude mcp add freefall -- freefall mcp
```

Codex（`~/.codex/config.toml`）：

```toml
[mcp_servers.freefall]
command = "freefall"
args = ["mcp"]
```

Cursor（`.cursor/mcp.json`）：

```json
{ "mcpServers": { "freefall": { "command": "freefall", "args": ["mcp"] } } }
```

工具：

| 工具 | 做什么 |
|---|---|
| `freefall_observe` | 最新的屏幕帧，加上标签、模式和任务 |
| `freefall_run_task` | 启动任务（`text`、`mode`，可选 `provider` 和 `decider`）；返回任务 id |
| `freefall_task_status`、`freefall_tasks` | 跟进一个任务或列出任务 |
| `freefall_act` | 发送命令行，经过校验并走安全门 |
| `freefall_decide` | 就当前帧向决策模型提出带类型的问题 |
| `freefall_point` | 把一个鼠标步骤（`Click the "Apply" button`）交给可选的指针通道 |
| `freefall_stop` | 停止规划器并取消待处理的命令 |
| `freefall_set_mode` | 空闲时在 `dry-run`、`background`、`drive` 和 `guide` 之间切换 |

当 app 已连接时运行 `freefall serve`，MCP server 就会通过同一个 brain 驱动 app。没有 app 连接时，它自己采集屏幕，并且只在演练模式下运行。

## 使用任意模型

| 提供商字符串 | 用途 |
|---|---|
| `openai:<model>` | OpenAI Responses API，流式 |
| `openai-realtime:<model>` | 基于 WebSocket 的 OpenAI Realtime |
| `anthropic:<model>` | Anthropic Messages API，流式 |
| `gemini:<model>` | Google Gemini，流式 |
| `gemini-live:<model>` | Gemini Live API（输入音频和帧） |
| `gemini-computer-use:<model>` | Gemini Computer Use，操作转换为命令 |
| `openrouter:<model id>` | OpenRouter 上的任意模型，例如 `openrouter:anthropic/claude-haiku-5.5` |
| `deepseek:<model>` | DeepSeek Chat Completions，关闭思考的流式，例如 `deepseek:deepseek-flash`（`deepseek-v4-pro` 不能读图） |
| `ollama:<model>`、`lmstudio:<model>`、`vllm:<model>`、`openai-compatible:<model>` | 本地或自托管服务器 |
| `chatgpt:` 或 `chatgpt:<model>` | 你的 ChatGPT 方案，无需 API 密钥：运行你已安装并登录的 Codex CLI（`codex login`），限制为一个只返回命令行的工具（无 shell、应用、网页搜索或 MCP 服务器，只读，临时）。应用里：设置 > 模型 > 使用我的 ChatGPT 方案 |

决策模型（`--decider`）：`openai:gpt-6-luna`（OpenAI Decisions API）、`structured:<provider string>`（来自上述任意提供商的 JSON 回答）、`jev`（TypeSafe）、`jev:openrouter:typesafe/jev-1.14`（通过 OpenRouter 的 Decisions API 使用 Jev，与规划模型用同一个 OpenRouter 密钥）、`nemotron`（在你自己的 vLLM 或 SGLang 服务器上运行 NVIDIA Nemotron 3.5 Decision 8B，无需密钥，仅文本：不发送帧，安全门保留离线检查作为最低防线，格式错误或空回复会先询问而不是直接执行，实时模式的 `check` 工具和 MCP 的 `decide` 不能用；`FREEFALL_NEMOTRON_BASE_URL`，默认 `http://127.0.0.1:8000/v1`）、`local`（离线启发式，未设置密钥时使用）。

用 `run --voice` 时，如果语音转文字失败，或决策模型无法判断你是否在对它说话，Freefall 会继续听。等待第一个请求时，每种失败只报告一次，并会指向 `--stt` 或 `--decider`。

用 `run --voice-file` 时，决策模型会检查你是否在对 Freefall 说话。如果模型没有回答，Freefall 会跳过这句话并继续听。文件结束时如果还没有可接受的请求：转写或决策失败则以退出码 3 退出，只是静默或背景说话则退出码 1。

按住说话的语音转文字（`--stt`）：默认 `openai:gpt-4o-mini-transcribe`、`deepseek:asr`、`gemini:<model>`，或在这台电脑上无需密钥（见下表）。当模型是 DeepSeek 且没有设置 OpenAI 密钥时，`freefall serve` 和 app 会自动使用 `deepseek:asr`。

| 模型 | 下载大小 | 备注 |
|---|---|---|
| `parakeet:v3` | 670 MB | 推荐，25 种欧洲语言 |
| `canary:180m-flash` | 580 MB | 英语、法语、德语或西班牙语，由 `stt_language` 或系统偏好选择 |
| `whisper:small` | 250 MB | 99 种语言，单词较弱 |
| `whisper:turbo` | 1.1 GB | 99 种语言，Intel Mac 上慢 |

在 app 中，到 设置 > 语音 下载并选择。命令行：先 `freefall speech-model install parakeet:v3`，再 `freefall serve --stt parakeet:v3`。语音引擎（ONNX Runtime，约 121 MB）随 Freefall.dmg 一起提供；源码安装会在 Python 为 3.12 或 3.13 时加上它（`make app`，或 `pip install -e '.[local-stt]'`）。之后不会再安装 Python 包：设置 > 语音 只下载模型。使用本地模型期间，你的语音留在本机，实时模式保持关闭。文件来自 Hugging Face，固定到某个 revision 并用 SHA-256 校验；已由 Handy 下载过的副本会复用。之后转写完全离线。Parakeet 和 Canary 来自 NVIDIA（CC BY 4.0），Whisper 来自 OpenAI；ONNX 文件来自 istupakov 和 onnx-community。

删除模型：运行 `freefall speech-model remove <model>`，例如 `freefall speech-model remove parakeet:v3`。如果 Windows 提示文件被占用，关闭使用该模型的程序再重试。模型文件夹删除后，命令会打印 `missing`。

密钥只在调用时从环境变量（`OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`GEMINI_API_KEY`、`OPENROUTER_API_KEY`、`DEEPSEEK_API_KEY`……）读取，从不写入磁盘。可用 `--key-env anthropic=MY_CLAUDE_KEY` 改用其他变量名。见 `.env.example`。

指针通道（可选）：设置 `FREEFALL_POINTER=dexter` 和 `FREEFALL_DEXTER_URL=ws://host:port/ws` 指向运行中的 Dexter-1 服务器后，规划模型可以写 `point "Click the \"Apply\" button"`，由一个小指针模型找到目标。它返回的点击、滚动和拖动都要经过同样的安全门和模式。它只能看到客户端目标那个应用的帧。在 M1 Pro（MLX）上一步约 0.95 秒；4090 级 GPU 约为 0.13 秒。`freefall doctor` 会检查连接。指示文本和应用的帧会发送到该服务器：远程请用 `wss://` 或 SSH 隧道，并设置 `DEXTER_SERVER_KEY`（服务器端）和 `FREEFALL_DEXTER_KEY`（Freefall）；除非设置 `FREEFALL_DEXTER_ALLOW_CLEARTEXT=1`，指向其他主机的 `ws://` 会被拒绝。

## 为什么它这么快

- **连续屏幕，而不是一轮轮的截图。** 帧随屏幕变化不断流入，因此规划模型总能看见最新的画面，无需等待一次采集。
- **命令逐行派发。** 模型还在写第二行时，第一次点击就已经执行。
- **快速判断交给决策模型。** 是/否和单选问题交给专门为此构建的模型，而不是规划模型。在一张截图上，五个带类型的判断在 OpenAI Decisions API 上花了 736 ms，而 Responses API 到首段文字用了 2,619 ms（单次运行，并非基准测试）。
- **风险检查与流式输出重叠。** 每行命令一到就立刻评估，所以安全不用等整个回复结束。

### 延迟

从松开说话键到第一个被确认的操作，在 Apple M1 Pro 上各 20 次，离线，使用 20 ms 内确认的模拟应用：

| 请求 | 仅 Freefall（模型立即回答） | 加上实测模型时间 |
|---|---:|---:|
| 即时命令（“scroll down”），无模型 | 23 ms p50、27 ms p95 | 24 ms p50、33 ms p95 |
| 向输入框输入文字（元素命令） | 46 ms p50、56 ms p95 | 1,232 ms p50、1,408 ms p95 |
| 点击像素（等待安全决策） | 45 ms p50、49 ms p95 | 1,678 ms p50、1,816 ms p95 |

模型还要加上首 token 时间：在我们的实际运行中，通过 OpenRouter 使用 Gemini 3.1 Flash Lite 的中位数为 1.2 秒。点像素还要等一次安全决策，OpenAI Decisions API 上中位数约 0.4 秒；向普通输入框输入一行纯文本则在本地以微秒级检查。不含语音转文字：请加上你所选语音模型的时间。实时模式（默认 Gemini Live）在单个会话里听、看、回答，不在这些数字中。原始运行数据和完整表格：[BENCHMARKS.md](BENCHMARKS.md) 的 “Push to talk”。

从说完到收到反馈、第一个动作和第一个回答：[BENCHMARKS.md](BENCHMARKS.md)。基准测试离线运行，不用模型或网络（`make bench-speed`），该页面由提交的原始运行数据生成。

## Freefall 对比

<p align="center">
  <img src="assets/freefall-feature-compare.png" alt="Freefall 与下表中两个产品在开源、模型、平台和价格方面的对比。Freefall：MIT、任意模型、macOS，除模型用量外免费。">
</p>

| | Freefall | OpenAI Skydive | HeyClicky |
|---|---|---|---|
| 开源 | 是，MIT | 否 | 否（存在旧 MIT 快照） |
| 模型 | 任意：OpenAI、Anthropic、Gemini、OpenRouter、本地 | 仅 OpenAI | 由厂商选定 |
| 平台 | macOS；Windows 和 Linux 预览 | macOS | macOS 和 Windows |
| 价格 | 免费，你只需支付模型用量 | ChatGPT Pro，每月 $100 起 | 免费档，$20 和 $100 方案 |

其他产品的信息截至 2026 年 12 月。

## 命令语法

```
move X Y            click X Y [left|right|middle] [xN]     double X Y
drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
press KEY[+KEY]     hold KEY | release KEY                  wait MS
hold mouse [left|right|middle] | release mouse
inspect X Y W H     say "short spoken reply"                done "summary"
task add "..." | task activate ID | task done ID | note "..."
point "Click the \"Apply\" button"   (pointer lane, when configured)
press #N            type #N "text"      focus #N             (accessibility element N)
open "Safari"       open "Downloads"                        (open an app or a folder)
open "https://example.com"   open "mailto:hello@example.com"  (Mac app, web page or mail draft)
point X Y ["label"] | point #N ["label"]                     (Guide mode: show, never act)
circle X Y R        arrow X1 Y1 X2 Y2   highlight X Y W H    clear   (ink on the overlay)
```

**即时命令。** 这些请求跳过模型：brain 先匹配它们，然后通过同样的安全门和模式发送上面的命令行。

| 说或输入 | 执行 |
|---|---|
| scroll up / down [N]、scroll down a bit | 在指针处（按住说话）或屏幕中心执行 `scroll` |
| next tab、previous tab | `press control+tab`、`press control+shift+tab` |
| zoom in、zoom out | `press cmd+=`、`press cmd+-` |
| press cmd+t、press return | `press ...` |
| click、double click、right click | 松开说话快捷键（默认 ⌃Space）时指针所在地 |
| type hello、type "see you at 5, ok" | `type "..."`（读起来像任务的话请加引号） |
| open Safari、open the Downloads folder | `open "..."`：Background 打开时不抢焦点，Drive 把它带到前台，Dry-run 只检查名字 |
| open example.com、open github.com/trending | Mac 应用会给带有真实顶级域名的裸域名加上 `https://`，并在默认浏览器中打开。说出的一个句号会被去掉（“Open Amazon.com.”）；应用名如 “Open Notes.” 仍会打开该应用。私有模式要求用共享的浏览器。 |
| open mailto:hello@example.com?subject=Hello%20there | 在默认邮件应用中起草邮件。只支持 `subject` 和 `body`。私有模式拒绝邮件草稿。 |
| again、a little more | 在 15 秒内重复上一次滚动（或它的一半） |

在 macOS 上，即使 Mac 使用其他语言，`open` 也能使用应用的本地化显示名。在试过文件名和运行中的应用后，Freefall 会检查常用 Applications 文件夹中的名称和 bundle identifier。翻译名永远不会优先于另一个应用的文件名、bundle identifier 或 Info.plist 名称。若有多个已安装应用在同一层级匹配，则什么都不打开：请用确切文件名或 bundle identifier。在私有模式下，`open` 仍只会打开被共享的应用，无论你用它的哪个名字。

坐标是截图像素；执行器会把它们映射到屏幕点。当应用把自己限制为单个目标应用时，每一轮还会把该应用的无障碍元素列为 `#N`，模型可以按编号操作元素，而不是猜像素。应用会在操作前再次检查该元素，如果它变了就拒绝。

对于使用 0–1000 网格的模型，Guide 会把笔或记号笔的每个点缩放到截图上。它会把方框、高亮、椭圆和橡皮擦的边界裁剪到画面内。如果一条线或箭头的两端落在同一个像素上，Guide 会拒绝它。

## 什么会离开你的电脑

Freefall 运行时，会像其他屏幕智能体一样把你的屏幕流给你选择的模型。第一次，在发送任何帧之前，会有一个屏幕说明这一点：“Freefall 在运行期间会把你的屏幕、语音以及你正在使用的应用的文字发送给 <provider>。” 你只需接受一次。连接期间，菜单栏会显示什么发往哪里：工作时显示 “Screen → OpenAI”，空闲时显示 “Shared with OpenAI when you ask”，路由把请求转发时显示 “OpenRouter (Google model)”。

Windows 和 Linux 预览版在终端中做同样的事。带 `--text` 的运行会打印 brain 报告的托管服务，并在第一帧之前等待按 Enter；`--yes` 在命令行上表示接受。答案保存在 `~/.freefall/client-consent.json`，如果一次运行指定了尚未接受的服务，会再次询问。不带 `--text` 的运行只检查连接，不发送帧。`--fake` 发送测试图像，绝不发送你的屏幕，也不会询问。

| 什么 | 整个屏幕（默认） | 私有模式（一个应用） |
|---|---|---|
| 屏幕帧 | 所用显示器上的每个窗口 | 仅该应用的窗口，其余为黑色 |
| 语音 | 按住说话快捷键（默认 ⌃Space）时，或实时模式开启时始终 | 同上 |
| 无障碍文本 | 正在操作的应用；绝不包括密码框 | 仅该应用；绝不包括密码框 |

| 谁收到 | 什么 | 多久一次 |
|---|---|---|
| 你的模型（OpenRouter、OpenAI、Anthropic、Google、DeepSeek） | 最新的帧、任务、无障碍文本、你对当前应用的备注 | 每个规划回合一次 |
| 实时模型（默认 Google，或 OpenAI） | 语音和屏幕 | 实时模式开启期间：说话时约每秒 1 帧 |
| DeepSeek（若它是你的模型、未保存 OpenAI 密钥且未选择本机语音模型） | 按住说话的音频 | 每次按住说话 |
| OpenAI（若已保存其密钥） | 按住说话的音频（除非选择了本机语音模型）；用于安全检查的操作和帧 | 每次按住说话；每次点击或输入的文本 |

本地模型会把一切都留在你的 Mac 上。设置 > 隐私 可在整个屏幕和私有模式之间切换。

## 安全

Freefall 为你操作，同时不挡你的路，而且你随时可以让它停下：

- **应用里默认后台模式。** 它在你的应用里操作，指针保持不动。演练（只规划、不发送任何输入）和驾驶（真实的鼠标和键盘，需在设置中主动开启）只需一次点击。命令行默认保持演练，除非你传 `--live` 并确认。
- **只在无法撤销的操作前询问。** 发送消息或邮件、删除、购买和付款、输入凭据前都会询问，退出应用和关闭窗口或标签页也会。设置 > 安全 可以关闭这些确认；退出应用和关闭窗口或标签页仍会询问。
- **按两下 Esc 停止一切。** 在一秒内按两次；按住的键会被释放。`--live` 如果不能监听这个操作就拒绝启动。
- **你的输入优先。** 在 CLI 以及应用的驾驶和演练模式下，移动鼠标或打字会停止智能体。在后台模式中，它操作时你可以在其他应用继续工作，按两下 Esc 仍会停止它。使用游戏手柄、头部指针或其他辅助指针时，可在 设置 > 安全 > 指针容差 中设为 辅助：指针漂移不再算作接手，但刻意的移动、点击或按键仍然算。
- **密码不离开。** 绝不读取或发送密码框和安全输入框的值。
- **没有遥测。** 计时日志留在你机器的 `runs/` 下。帧只发送给你选择的模型提供商；如果不能接受，请使用本地模型。
- **MCP 留在本地。** HTTP 绑定到 `127.0.0.1` 且需要 bearer token。任何拿到 token 的人都能使用同一个 brain 并看到屏幕图像。请只与信任的客户端分享。

请私下报告漏洞；见 [SECURITY.md](SECURITY.md)。

## 常见问题

**我需要 API 密钥吗？** 试用不需要：Demo 模型是脚本化的，离线运行；通过 Ollama 使用本地模型也不需要密钥。真正干活时，一个 OpenRouter 密钥就能用上大多数模型；OpenAI、Anthropic 和 Gemini 的密钥也可以直接使用。

**我的密钥去哪了？** 应用把它们保存在登录钥匙串中，并把 brain 需要的密钥（模型密钥、实时模型密钥，以及用于语音的 OpenAI 密钥）作为那个进程的环境变量交给它启动的 brain。你自己启动的 brain 和命令行则读取你的环境变量。密钥绝不写入文件或日志；如果提供商错误把密钥回显出来，会在显示或记录前清除。

**我的 Ollama 兼容端点需要 Bearer 密钥。** 在启动 brain 的进程环境中设置 `OLLAMA_API_KEY`，并在 brain 的配置（`~/.config/freefall/config.toml`）中设置网关 URL：

```toml
[base_urls]
ollama = "http://127.0.0.1:12345/v1"
```

把示例 URL 换成你的网关 URL；网关在另一台主机上时请用 HTTPS。密钥只会发送到该地址，`openai-compatible:<model>` 保留它自己的 `OPENAI_COMPATIBLE_API_KEY`。要从其他变量读取密钥，就在 `[keys]` 下为它命名，例如 `ollama = "OPENAI_COMPATIBLE_API_KEY"`。Freefall.app 启动的 brain 只会收到保存在应用中的密钥，而应用目前还没有 Ollama 密钥输入框：请自己启动 brain，并在 设置 > Brain 中关闭“自动启动 brain”。

**什么会离开我的 Mac？** Freefall 运行时你的整个屏幕（私有模式下是一个应用的窗口）、按住说话快捷键（默认 ⌃Space）时或实时模式开启时的语音，以及你正在使用的应用的文字，都会发送给你选的提供商。见[什么会离开你的电脑](#什么会离开你的电脑)。没有遥测。若不想让任何东西离开机器，请选择本地模型。

**它会接管我的鼠标吗？** 只在驾驶模式下，而且你必须在设置中允许。演练不发送任何输入，后台模式在你的应用里操作而指针保持不动。所有模式下按两下 Esc 都会停止一切。

**`freefall models` 里的 `network (cache write failed)` 是什么意思？** 列表是新的，但 Freefall 无法把它保存下来供离线使用。请确认配置的 `data_dir` 下的 `catalog` 文件夹可写，然后用 `--refresh` 重试。

**我需要 Xcode 吗？** 不需要。Command Line Tools 可以构建并测试全部内容。

**应用说找不到它的 brain。** 在 Freefall 文件夹中运行 `make app`（它会记录 brain 在哪里），然后点按“重试”。`make doctor` 会解释其他缺什么。

**Windows 或 Linux？** 预览版。Freefall 运行在 macOS 14 或更高版本上，v0.2.0 增加了 Windows 预览（MSI 安装包，尚未签名）和 Linux 预览（用于 X11 和 Wayland 的 AppImage），见 [releases 页面](https://github.com/walidboulanouar/freefall/releases)。两者都还需要在真实机器上做更多测试，所以请预期粗糙之处并反馈你发现的问题。

<a id="intel-mac"></a>**Intel Mac？** v0.2.0 不支持，也没有测试。`Freefall-macOS.dmg` 只为 Apple 芯片构建。源码安装（`make app`）会卡在 `cryptography` 包：从 49 版起它不再为 Intel Mac 提供现成的 wheel，于是 pip 要构建它，这需要 Rust 工具链和 OpenSSL 3（macOS 只有 LibreSSL）。Freefall 不固定旧版 `cryptography`，因为那些版本有已知的安全公告。仍想冒风险一试：用 [rustup](https://rustup.rs) 安装 Rust，再装 OpenSSL 3（例如 Homebrew 的 `openssl@3`），然后运行 `export OPENSSL_DIR="$(brew --prefix openssl@3)"` 和 `make app`（细节见 [cryptography 安装文档](https://cryptography.io/en/latest/installation/#building-cryptography-on-macos)）。其他部分在 Intel Mac 上可能仍然不工作。

## 路线图

- 签名并公证的应用下载，这样你不需要自己构建应用。
- MCP 服务器：更多工具和远程 brain。
- 更多提供商和决策后端。
- 发布跨模型的延迟基准。

## 参与贡献

欢迎 Pull Request。测试离线运行，不用网络也不需要真实输入。阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 了解环境搭建和让它在别人的机器上安全运行的规则。

**我们如何审阅贡献。** 每个改动都由维护者在合入前审阅。自 2026 年 12 月 15 日起，外部 Pull Request 不会原样合并：我们会把改动连同测试移植到自己的树上，在 commit 中指明 PR 并把它作者列为共同作者。只有 `make ci` 通过才会合入（所有测试离线运行、密钥扫描、依赖审计、工作流策略）。安全门仍会在发送、删除、购买、付款和凭据前询问，没有回答就是不。详见 [CONTRIBUTING.md](CONTRIBUTING.md#how-we-review-contributions)。

```bash
make test                     # 先 Python 测试，再 Swift 测试（CI 在 macOS 上运行同样的）
```

## 许可证

MIT。见 [LICENSE](LICENSE)。

可选指针通道与 Steelman Labs 的 [Dexter-1 0.8B](https://huggingface.co/SteelmanLabs/Dexter-1-0.8B) 通信，其模型和[服务器代码](https://github.com/Steelman-Labs/dexter)使用 Apache 2.0 许可证。两者都不随附；请自行运行服务器。
