# Use Magpie or CC Switch with Freefall

[简体中文](model-gateways.zh-CN.md)

Use either gateway as Freefall's planner. Choose a model that accepts images over the route you use. The gateway can forward your task, screenshots and app text to its upstream provider even when the gateway address is `127.0.0.1`. See [what Freefall shares](../README.md#what-leaves-your-computer).

The examples use the `freefall` CLI. From a source checkout, use `.venv/bin/freefall` after [setting up the source build](../README.md#install). If you installed the macOS DMG in `/Applications` and don't have the CLI on PATH, use `"/Applications/Freefall.app/Contents/Resources/brain/python/bin/python3" -m freefall.cli` in place of `freefall`.

## Magpie · OpenAI Chat Completions

1. Start the [Magpie gateway](https://github.com/yetone/magpie#how-it-fits-together). Copy an exact model ID from `magpie models` or the gateway's `/v1/models` response. A `group/<name>` ID also works if the group routes to models that accept images.
2. Create `~/.config/freefall/magpie.toml` with the settings below. Replace `YOUR_PROVIDER/YOUR_MODEL` with the ID you copied, and change the port if you configured Magpie to use a different one.

```toml
provider = "openai-compatible:YOUR_PROVIDER/YOUR_MODEL"
decider = "local"
stt = "off"

[base_urls]
openai-compatible = "http://127.0.0.1:3425/v1"
```

3. In the terminal that will run Freefall, use the local token from **Gateway > Connect** (`magpie` by default). Keep the token in the environment.

```bash
export OPENAI_COMPATIBLE_API_KEY=magpie
freefall doctor --config ~/.config/freefall/magpie.toml \
  --ping --ping-spec 'openai-compatible:YOUR_PROVIDER/YOUR_MODEL'
```

If you use the [community Freefall agent plugin for Magpie](https://github.com/wishsoul/magpie-agent-freefall), it updates `~/.config/freefall/config.toml`. Use that file instead of the example profile, and start Freefall with the gateway key in its environment.

## CC Switch · Claude Code Routing

1. In [CC Switch](https://github.com/farion1231/cc-switch/blob/main/docs/user-manual/en/4-proxy/4.2-routing.md), choose **Claude Code > Routing**, start routing to a provider that accepts images, and leave CC Switch running. Use the model ID or alias that Claude Code sends to the route. Check the active configuration or CC Switch's request log for the requested model if you're unsure.
2. Create `~/.config/freefall/cc-switch.toml` with the settings below. Replace `claude-sonnet-5` if your route uses a different alias. The Freefall adapter appends `/messages` to the base URL, so keep `/v1` even if CC Switch shows only the host and port.

```toml
provider = "anthropic:claude-sonnet-5"
decider = "local"
stt = "off"

[base_urls]
anthropic = "http://127.0.0.1:15721/v1"

[keys]
anthropic = "CC_SWITCH_ROUTING_TOKEN"
```

3. Use CC Switch's `PROXY_MANAGED` routing placeholder. CC Switch supplies the upstream credential.

```bash
export CC_SWITCH_ROUTING_TOKEN=PROXY_MANAGED
freefall doctor --config ~/.config/freefall/cc-switch.toml \
  --ping --ping-spec 'anthropic:claude-sonnet-5'
```

## Test the model and connect the macOS app

- Check the row for your model under **Ping**. The ping sends a short text request and can incur charges. An `ok` reply checks text access. If it fails, check the address, token and requested model ID, then look at the gateway's request log.
- To check image input, keep the same profile and run `freefall run --config ~/.config/freefall/magpie.toml --dry-run --text 'Describe what is visible in the current window'`. Substitute `cc-switch.toml` if using CC Switch. Open a window you are comfortable sharing before running this. Dry-run sends the request and screen frame without injecting input. If the text ping works but the dry run reports an image error, check the upstream model and route for image support.
- For the macOS app, turn off **Start the brain automatically** in **Settings > Brain**. Quit Freefall if its managed brain still holds port `8765`. In the same terminal used for the ping, run `freefall serve --config ~/.config/freefall/magpie.toml` (or use `cc-switch.toml`). Leave it running, open Freefall and connect to `ws://127.0.0.1:8765/v1/session`. Select Dry-run for the first request.
- The example profiles use offline decisions and turn off push-to-talk transcription. You can [choose an on-device speech model](../README.md#voice-that-stays-on-your-mac) separately. Leave Live off when testing these routes. Live uses its own realtime provider.
