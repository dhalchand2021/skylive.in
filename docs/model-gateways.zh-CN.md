# 在 Freefall 中使用 Magpie 或 CC Switch

[English](model-gateways.md)

可以把任一网关设为 Freefall 的规划模型入口。请选择能通过当前路由接收图片的模型。即使网关地址是 `127.0.0.1`，网关仍可能把任务、截图和应用文字转发给上游模型服务。[查看 Freefall 发送的数据](../README.md#what-leaves-your-computer)

下面的命令使用 `freefall` CLI。如果你通过源码安装，请先[构建项目](../README.md#install)，再从仓库根目录运行 `.venv/bin/freefall`。如果你把 DMG 里的应用安装到了 `/Applications`，终端又找不到 `freefall`，可以用 `"/Applications/Freefall.app/Contents/Resources/brain/python/bin/python3" -m freefall.cli` 代替 `freefall`。

## Magpie · OpenAI Chat Completions

1. 启动 [Magpie 网关](https://github.com/yetone/magpie#how-it-fits-together)。从 `magpie models` 或网关的 `/v1/models` 响应中复制完整的模型 ID。如果路由组转发到支持图片的模型，也可以使用 `group/<组名>`。
2. 新建 `~/.config/freefall/magpie.toml`，写入以下配置。把 `YOUR_PROVIDER/YOUR_MODEL` 换成复制的模型 ID。如果改过 Magpie 的端口，请一并修改这里的地址。

```toml
provider = "openai-compatible:YOUR_PROVIDER/YOUR_MODEL"
decider = "local"
stt = "off"

[base_urls]
openai-compatible = "http://127.0.0.1:3425/v1"
```

3. 从 Magpie 的 **Gateway > Connect** 获取本地令牌，默认是 `magpie`。在运行 Freefall 的终端里设置环境变量。

```bash
export OPENAI_COMPATIBLE_API_KEY=magpie
freefall doctor --config ~/.config/freefall/magpie.toml \
  --ping --ping-spec 'openai-compatible:YOUR_PROVIDER/YOUR_MODEL'
```

如果使用 [Magpie 的社区 Freefall 插件](https://github.com/wishsoul/magpie-agent-freefall)，插件会更新 `~/.config/freefall/config.toml`。运行 Freefall 时可以使用该配置文件，并通过环境变量传入网关令牌。

## CC Switch · Claude Code 路由

1. 在 [CC Switch](https://github.com/farion1231/cc-switch/blob/main/docs/user-manual/en/4-proxy/4.2-routing.md) 中打开 **Claude Code > 路由**，选择支持图片的供应商，启动路由并保持 CC Switch 运行。使用 Claude Code 发给路由的模型 ID 或别名。可以从当前配置或 CC Switch 用量日志中查看请求的模型。
2. 新建 `~/.config/freefall/cc-switch.toml`，写入以下配置。如果你的路由使用其他别名，请替换 `claude-sonnet-5`。Freefall 会在基础地址后追加 `/messages`，所以这里需要保留 `/v1`。

```toml
provider = "anthropic:claude-sonnet-5"
decider = "local"
stt = "off"

[base_urls]
anthropic = "http://127.0.0.1:15721/v1"

[keys]
anthropic = "CC_SWITCH_ROUTING_TOKEN"
```

3. 使用 CC Switch 的路由占位令牌 `PROXY_MANAGED`。上游凭据由 CC Switch 在转发时填入。

```bash
export CC_SWITCH_ROUTING_TOKEN=PROXY_MANAGED
freefall doctor --config ~/.config/freefall/cc-switch.toml \
  --ping --ping-spec 'anthropic:claude-sonnet-5'
```

## 验证模型并连接 macOS 应用

- 在 **Ping** 下查看对应的模型。这个请求只发送简短的文本，可能产生模型费用。收到 `ok` 代表文本请求成功。如果失败，请检查地址、令牌和请求的模型 ID，再查看网关的请求日志。
- 要验证图片输入，沿用同一份配置，打开一个可以共享内容的窗口，再运行 `freefall run --config ~/.config/freefall/magpie.toml --dry-run --text 'Describe what is visible in the current window'`。如果用的是 CC Switch，请换成 `cc-switch.toml`。Dry-run 会发送任务和截图，不会注入鼠标或键盘输入。如果文本请求成功，但 Dry-run 返回图片错误，请检查上游模型和路由是否支持图片。
- 要在 macOS 应用中使用网关，先在 **Settings > Brain** 关闭 **Start the brain automatically**。如果应用启动的进程仍占用 `8765` 端口，先退出 Freefall。回到之前运行 Ping 的终端，运行 `freefall serve --config ~/.config/freefall/magpie.toml`，也可以换成 `cc-switch.toml`。保持进程运行，打开 Freefall 并连接 `ws://127.0.0.1:8765/v1/session`。首次测试请选 Dry-run。
- 示例配置使用离线判断，并关闭了按键说话的转录。需要语音输入时，可以单独[选择本机语音模型](../README.md#voice-that-stays-on-your-mac)。测试这两条路由时请保持 Live 关闭，Live 使用独立的实时模型。
