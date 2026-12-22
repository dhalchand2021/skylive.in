# Connect a local agent to Freefall

Check the [MCP tool list](README.md#use-it-from-other-agents-mcp) for the version of Freefall running the server. Freefall v0.3.0 lists nine tools. Each client controls which ones its model can call directly. Commands go through Freefall's safety gate. Drive requires consent in the app. A dry run can still capture the screen, so only connect clients you trust. Use the checks below to verify discovery without calling a tool.

**Mac sessions.** If it's safe to share your task list with the agent, look for a distinctive task in both the app and `freefall_tasks`. An empty list is inconclusive. A match helps identify the session. The modes available to that session depend on how the app connected. A session opened in Background offers Dry-run and Background, so Drive can report `mode unavailable on this client` even with **Allow Drive mode** on.

**Mac confirmations.** When Freefall asks for approval, look for **Waiting for you** on the Mac. In **Settings → Safety → Countdown**, the default is 3 seconds. The shorter of that setting and the time requested by Freefall applies. If the countdown expires, Freefall declines the command. This timer is separate from your MCP client’s request timeout.

These examples were tested on Apple silicon with the client and Freefall on the same Mac. In a cloud agent, `127.0.0.1` points to its cloud computer. Keep the server on loopback.

Choose **one** setup per client and merge it into your existing settings. From a source checkout, run `make venv` and `source .venv/bin/activate` to put `freefall` on your path.

* **Stdio** is the first example for each client. The client starts Freefall. Replace `/absolute/path/to/freefall` with the output of `command -v freefall`.
* **Streamable HTTP** is the second example. Start Freefall in the shell you will use to launch the client. Keep the token out of project files and logs.

```bash
export FREEFALL_MCP_TOKEN="$(openssl rand -hex 32)"
freefall mcp --http 127.0.0.1:8766 &
freefall_mcp_pid=$!
```

If authentication fails, check that the client and server have the same token. After testing, run `kill "$freefall_mcp_pid"` and `unset FREEFALL_MCP_TOKEN freefall_mcp_pid` in that shell.

**Linux v0.3.0.** The [installer](https://github.com/walidboulanouar/freefall/blob/v0.3.0/docs/install.sh#L144-L157) also names the AppImage `freefall`. [That launcher](https://github.com/walidboulanouar/freefall/blob/v0.3.0/clients/linux/packaging/AppRun#L55-L69) cannot start MCP. After `make venv`, check `"$PWD/.venv/bin/freefall" mcp --help` from the source checkout. If `command -v freefall` finds the AppImage, use the absolute path to `.venv/bin/freefall` for either transport. For stdio, keep `mcp` as a separate argument.

## ZCode Preview 4.2.0

The bundled CLI 0.18.4 reads `~/.zcode/cli/config.json`. Keep your user servers together under `mcp.servers`. With Freefall configured here, `mcp/list` missed a second stdio server listed only in `~/.agents/mcp.json`. Both appeared when we put them together under `mcp.servers`. Check [Settings → MCP Servers](https://zcode.z.ai/en/docs/mcp-services). The CLI's `app-server` reported nine Freefall tools on both transports.

In Plan mode, even `freefall_tasks` can require [approval](https://github.com/zai-org/ZCode/blob/82a618d43999f50b22115cfba5d602ec2c6b9e8b/apps/zcode-cli/docs/usage/05-permissions.md). In our noninteractive stdio check, the CLI exited with code 0 after a permission error and Freefall received no call. Check the tool result. In an interactive session, choose **Allow once** only if you intend to share the task list.

```json
{
  "features": { "mcp": true },
  "mcp": {
    "servers": {
      "freefall": {
        "type": "stdio",
        "command": "/absolute/path/to/freefall",
        "args": ["mcp"],
        "enabled": true,
        "timeoutMs": 15000
      }
    }
  }
}
```

Prefer stdio to avoid storing a token. For HTTP, replace `<token>` in a private user config with the value of `FREEFALL_MCP_TOKEN` and remove it after testing. A wrong token and the literal placeholder `${FREEFALL_MCP_TOKEN}` both returned HTTP 401 in this version.

```json
{
  "features": { "mcp": true },
  "mcp": {
    "servers": {
      "freefall": {
        "type": "http",
        "url": "http://127.0.0.1:8766/mcp",
        "headers": { "Authorization": "Bearer <token>" },
        "enabled": true,
        "timeoutMs": 15000
      }
    }
  }
}
```

## Pi Coding Agent 1.10.0

Edit [`~/.pi/agent/mcp.json`](https://docs.pi.dev/latest/mcp) and run `pi mcp list --json`. Both transports listed nine tools. A wrong token produced an authentication error.

Pi uses [`codemode` by default](https://github.com/earendil-works/pi/blob/23b38e60d3506a7fefc2b31db65e680f4d7a8350/packages/coding-agent/docs/mcp.md#L218-L263). A listed tool may still need Pi's `toolExposure` setting for direct access. In a `codemode` script, check the MCP result's `isError` flag. With an unknown task ID, `freefall_task_status` returned an error even though the script completed.

```json
{
  "mcpServers": {
    "freefall": { "command": "/absolute/path/to/freefall", "args": ["mcp"] }
  }
}
```

```json
{
  "mcpServers": {
    "freefall": {
      "url": "http://127.0.0.1:8766/mcp",
      "headers": { "Authorization": "Bearer ${FREEFALL_MCP_TOKEN}" }
    }
  }
}
```

## OpenClaw 2026.12.13

Edit [`~/.openclaw/openclaw.json`](https://docs.openclaw.ai/tools/mcp) and run `openclaw mcp probe freefall --json`. Both transports listed nine tools. A wrong token returned HTTP 401.

```json
{
  "mcp": {
    "servers": {
      "freefall": { "command": "/absolute/path/to/freefall", "args": ["mcp"] }
    }
  }
}
```

For stdio on a non-default brain port, add `"env": {"FREEFALL_PORT": "8766"}` next to `"args"` in `mcp.servers.freefall`. Replace `8766` with the brain's port. When we set the variable only on the OpenClaw parent process, the probe still listed nine tools, but a separate `freefall_tasks` call reached the default port (8765).

```json
{
  "mcp": {
    "servers": {
      "freefall": {
        "transport": "streamable-http",
        "url": "http://127.0.0.1:8766/mcp",
        "headers": { "Authorization": "Bearer ${FREEFALL_MCP_TOKEN}" }
      }
    }
  }
}
```

## OpenCode 1.19.6 and 2.6.0

Run `opencode --version` and edit [`~/.config/opencode/opencode.json`](https://opencode.ai/docs/mcp-servers/). Both versions connected with the examples below. They use the V1 layout, `mcp.freefall`. The [native V2 layout](https://opencode.ai/docs/migrate-v1/#mcp-servers) puts the same server under `mcp.servers.freefall`. Choose one layout.

Run `opencode mcp list` and look for Freefall to show `connected`. On 2.6.0 the first check could show an empty list while the server was starting. Check again on the same running server. On 1.19.6 a wrong token returned HTTP 401 even though the command exited successfully.

**Windows preview, source install.** In PowerShell with the Python environment active, run `(Get-Command freefall.exe).Source`. Use that path as the first item in `command`, doubling each backslash in JSON. The MSI launcher [`freefall-brain.cmd`](clients/windows/packaging/freefall-brain.cmd) starts `serve`, so it cannot replace the CLI here. The [Windows client](clients/windows/README.md) defaults to dry-run, which plans without clicking or typing. Background mode needs a named private app. The headless client cannot grant Drive consent.

```json
{
  "mcp": {
    "freefall": {
      "type": "local",
      "command": ["/absolute/path/to/freefall", "mcp"],
      "enabled": true,
      "timeout": 15000
    }
  }
}
```

```json
{
  "mcp": {
    "freefall": {
      "type": "remote",
      "url": "http://127.0.0.1:8766/mcp",
      "headers": { "Authorization": "Bearer {env:FREEFALL_MCP_TOKEN}" },
      "oauth": false,
      "enabled": true,
      "timeout": 15000
    }
  }
}
```

### MiMo Code 0.1.18

Put either OpenCode V1 example above in [`~/.config/mimocode/mimocode.jsonc`](https://github.com/XiaomiMiMo/MiMo-Code/blob/v0.1.18/README.md) or `$XDG_CONFIG_HOME/mimocode/mimocode.jsonc` if set. Run `mimo mcp list` and look for `freefall connected`. With a missing, empty or incorrect HTTP token the CLI showed `401` and still exited 0. Freefall returned all nine tools over both transports. The CLI shows the connection status without listing the tool names.

## VS Code 1.151.0 (editor-managed servers)

For an existing [editor-managed configuration](https://code.visualstudio.com/docs/agents/reference/mcp-configuration#editor-managed-configuration-for-local-harness-compatibility), edit the profile's `mcp.json` (`User/mcp.json` under the user data directory for the default profile). The Local harness is deprecated. For a new native Copilot setup, use [Copilot's own configuration](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) with `mcpServers`. The examples below use the editor's `servers` format.

```json
{
  "servers": {
    "freefall": {
      "type": "stdio",
      "command": "/absolute/path/to/freefall",
      "args": ["mcp"]
    }
  }
}
```

For HTTP, start a fresh VS Code process from the shell where you exported `FREEFALL_MCP_TOKEN`. An already running instance may have a different environment.

```json
{
  "servers": {
    "freefall": {
      "type": "http",
      "url": "http://127.0.0.1:8766/mcp",
      "headers": { "Authorization": "Bearer ${env:FREEFALL_MCP_TOKEN}" }
    }
  }
}
```

Run **MCP: List Servers** in the Command Palette, choose **freefall**, then **Start Server** if stopped. Open **Show Configuration** from the same server menu and check the tool count. In our tests **9 tools** appeared on a successful connection. With a wrong token, VS Code still showed **Running**, but the server returned HTTP 401 and the tool count was absent. Both examples passed discovery without a tool call or a signed-in Copilot session.

## Qwen Code 0.30.6

Edit [`~/.qwen/settings.json`](https://qwenlm.github.io/qwen-code-docs/en/users/features/mcp/). For Streamable HTTP, use `httpUrl` and start Qwen Code from the shell where you exported `FREEFALL_MCP_TOKEN`. Leave the variable reference in the file.

```json
{
  "mcpServers": {
    "freefall": { "command": "/absolute/path/to/freefall", "args": ["mcp"] }
  }
}
```

```json
{
  "mcpServers": {
    "freefall": {
      "httpUrl": "http://127.0.0.1:8766/mcp",
      "headers": { "Authorization": "Bearer ${FREEFALL_MCP_TOKEN}" }
    }
  }
}
```

Run `qwen mcp list` and look for **Connected**. A missing or wrong token showed **Disconnected** even though the command exited with code 0. To check discovery, run `/mcp` in a Qwen Code session, select **freefall**, then **View tools**. Both setups listed nine Freefall tools. These discovery steps do not call a tool.

Qwen can ask for approval even for `freefall_tasks` and `freefall_task_status` in default mode. If you want to share that task information, check the server, tool and arguments, then choose **Yes, allow once** for a single read. Look for the task result. A connection error after approval leaves delivery uncertain.

## Kimi Code CLI 2.10.1

Edit [`~/.kimi-code/mcp.json`](https://moonshotai.github.io/kimi-code/en/customization/mcp.html) or `$KIMI_CODE_HOME/mcp.json` if you set that directory. For HTTP, launch `kimi` from the shell where you exported `FREEFALL_MCP_TOKEN`. Put the variable name in `bearerTokenEnvVar` and keep the token itself out of the file.

```json
{
  "mcpServers": {
    "freefall": { "command": "/absolute/path/to/freefall", "args": ["mcp"] }
  }
}
```

```json
{
  "mcpServers": {
    "freefall": {
      "url": "http://127.0.0.1:8766/mcp",
      "bearerTokenEnvVar": "FREEFALL_MCP_TOKEN"
    }
  }
}
```

Run `/mcp` at the Kimi Code prompt. Look for **freefall**, **connected**, the chosen transport and the tool count. We saw **9 tools** before signing in or starting a model session. An empty or missing variable produced a local error. A wrong token reached Freefall and returned HTTP 401. In all three cases the panel showed **failed** and **0 tools**.

## GitHub Copilot CLI 1.0.129

Edit [`~/.copilot/mcp-config.json`](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers) or `$COPILOT_HOME/mcp-config.json` if you set that directory. For HTTP, start Copilot from the shell where you exported `FREEFALL_MCP_TOKEN`. Leave the variable reference in the file.

```json
{
  "mcpServers": {
    "freefall": { "command": "/absolute/path/to/freefall", "args": ["mcp"], "tools": ["*"] }
  }
}
```

```json
{
  "mcpServers": {
    "freefall": {
      "type": "http",
      "url": "http://127.0.0.1:8766/mcp",
      "headers": { "Authorization": "Bearer $FREEFALL_MCP_TOKEN" },
      "tools": ["*"]
    }
  }
}
```

Use a Copilot CLI setup that can already open an interactive session. In a folder you trust, start `COPILOT_MCP_TOOL_CACHE=false copilot` for a [fresh tool list](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference#tool-snapshot-caching). Keep Manual Approval on.

Enter `/mcp get freefall` at the interactive prompt and compare the names with the server's tool list. We saw all nine names. A missing, empty or incorrect HTTP token produced `requires authentication`. The shell commands `copilot mcp list` and `copilot mcp get freefall` showed the configuration without contacting Freefall in our checks.
