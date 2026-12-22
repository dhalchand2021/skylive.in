# Use Freefall from other AI apps (MCP)

`freefall mcp` lets another AI app watch the screen and run tasks through Freefall. Every app below gets the same nine tools, and every call goes through the same safety checks as the Freefall app: `drive` mode still needs the app's explicit consent, and with no app connected the server only runs in `dry-run`.

| Tool | What it does |
|---|---|
| `freefall_observe` | Latest screen frame plus label, mode and tasks |
| `freefall_run_task` | Start a task; returns a task id |
| `freefall_task_status`, `freefall_tasks` | Follow one task or list them |
| `freefall_act` | Send command lines, validated and passed through the safety gate |
| `freefall_decide` | Ask the decision model typed questions about the current frame |
| `freefall_point` | Hand one mouse step to the optional pointer lane |
| `freefall_stop` | Stop the planner and cancel pending commands |
| `freefall_set_mode` | Switch between `dry-run`, `background`, `drive` and `guide` while idle |

Most apps have two setups. **Local** starts `freefall mcp` for you over stdio and needs no token. **Network** talks to a server you start yourself on `127.0.0.1`, protected by a secret token. Pick local unless the app can't start commands. Provider keys go in the environment where the server starts. Claude Desktop's config file only starts local stdio servers, so it has just the local setup.

If an app says it cannot find `freefall`, use the full path instead: `command -v freefall` on macOS and Linux, `(Get-Command freefall).Source` in PowerShell.

## Network setup (once)

The token must be at least 32 printable characters with no spaces. Make one:

```bash
# macOS / Linux
openssl rand -hex 32
```

```powershell
# Windows PowerShell (no openssl needed)
$b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); -join ($b | ForEach-Object { $_.ToString('x2') })
```

Start the server in a terminal and leave it running. The host must be exactly `127.0.0.1`:

```bash
# macOS / Linux
export FREEFALL_MCP_TOKEN=<your token>
freefall mcp --http 127.0.0.1:8766
```

```powershell
# Windows PowerShell
$env:FREEFALL_MCP_TOKEN = '<your token>'
freefall mcp --http 127.0.0.1:8766
```

Clients use `http://127.0.0.1:8766/mcp` and send `Authorization: Bearer <token>`. A missing or wrong token gets a 401, and a token that is too short stops the server at startup. Where an app below reads the token from `FREEFALL_MCP_TOKEN`, set that variable in the terminal you start the app from.

## Gemini CLI

Tested with Gemini CLI 0.73.0 on Windows 11.

Local:

```bash
gemini mcp add -s user freefall freefall mcp
gemini mcp list
```

Network, in `~/.gemini/settings.json` (Gemini fills in `$FREEFALL_MCP_TOKEN` from your environment):

```json
{
  "mcpServers": {
    "freefall": {
      "httpUrl": "http://127.0.0.1:8766/mcp",
      "headers": { "Authorization": "Bearer $FREEFALL_MCP_TOKEN" }
    }
  }
}
```

`gemini mcp list` shows `Connected` when it works and `Disconnected` for a wrong token. Gemini only starts MCP servers in folders you have trusted. Without `-s user` the server is added to the current project only, and Gemini refuses to change settings in a folder you have not trusted.

## Codex CLI

Tested with Codex CLI 0.177.4 on Windows 11.

Local:

```bash
codex mcp add freefall -- freefall mcp
```

Network:

```bash
codex mcp add freefall --url http://127.0.0.1:8766/mcp --bearer-token-env-var FREEFALL_MCP_TOKEN
```

Both write to `~/.codex/config.toml`. For the network setup, Codex reads the token from `FREEFALL_MCP_TOKEN` when it starts, so set the variable before you start Codex. `codex mcp list` only reads the file; it does not connect.

## Continue

Tested with the Continue CLI (`cn`) 1.5.47 on Windows 11. The editor extensions read the same `config.yaml`.

Local, in `config.yaml` in your Continue folder (`~/.continue` by default):

```yaml
mcpServers:
  - name: freefall
    command: freefall
    args:
      - mcp
```

Network:

```yaml
mcpServers:
  - name: freefall
    type: streamable-http
    url: http://127.0.0.1:8766/mcp
    requestOptions:
      headers:
        Authorization: Bearer ${{ secrets.FREEFALL_MCP_TOKEN }}
```

Continue looks up `secrets.FREEFALL_MCP_TOKEN` in the environment and in a `.env` file in the same Continue folder. If the token is wrong, Continue reports `MCP server(s) failed to load` with a `Streamable HTTP error`.

## Claude Desktop

Documented against Claude Desktop 19.9903.1. Its `claude_desktop_config.json` starts local stdio servers only; remote connectors are a separate OAuth/public-HTTPS flow, so use the local setup here.

In `~/Library/Application Support/Claude/claude_desktop_config.json` on macOS (`%APPDATA%\Claude\claude_desktop_config.json` on Windows, `~/.config/Claude/claude_desktop_config.json` on Linux):

```json
{
  "mcpServers": {
    "freefall": {
      "command": "freefall",
      "args": ["mcp"]
    }
  }
}
```

Restart Claude Desktop after saving. If `freefall` is not on its PATH, use the full path from `command -v freefall` or `(Get-Command freefall).Source` as `command`.

## VS Code (Copilot)

Documented against the VS Code 1.151 MCP configuration reference. For all workspaces, edit `~/.copilot/mcp-config.json`; to share a server with a workspace, use `.mcp.json` at the workspace root. Both use `mcpServers`.

Local:

```json
{
  "mcpServers": {
    "freefall": {
      "type": "stdio",
      "command": "freefall",
      "args": ["mcp"]
    }
  }
}
```

Network:

```json
{
  "mcpServers": {
    "freefall": {
      "type": "http",
      "url": "http://127.0.0.1:8766/mcp",
      "headers": {
        "Authorization": "Bearer ${FREEFALL_MCP_TOKEN}"
      }
    }
  }
}
```

Set `FREEFALL_MCP_TOKEN` in the environment of the process that runs the Copilot connection, then restart VS Code. If your install still uses the older `.vscode/mcp.json` editor-managed format, that file uses `servers` instead of `mcpServers` and `${env:FREEFALL_MCP_TOKEN}` in header values.

## Zed

Documented against Zed 1.32 docs. Edit `~/.config/zed/settings.json` (`%APPDATA%\Zed\settings.json` on Windows), or add the same `context_servers` entry to `.zed/settings.json` for one project.

Local:

```json
{
  "context_servers": {
    "freefall": {
      "command": "freefall",
      "args": ["mcp"],
      "env": {}
    }
  }
}
```

Network:

```json
{
  "context_servers": {
    "freefall": {
      "url": "http://127.0.0.1:8766/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_TOKEN"
      }
    }
  }
}
```

Zed does not expand environment variables in remote-server headers, so replace `YOUR_TOKEN` with the token and keep `settings.json` private. Prefer the local setup unless you need the network path.

## Goose

Documented against Goose 1.63 docs. Edit `~/.config/goose/config.yaml` (`%APPDATA%\Block\goose\config\config.yaml` on Windows).

Local:

```yaml
extensions:
  freefall:
    name: freefall
    type: stdio
    cmd: freefall
    args: ["mcp"]
    enabled: true
    timeout: 300
```

Network:

```yaml
extensions:
  freefall:
    name: freefall
    type: streamable_http
    uri: http://127.0.0.1:8766/mcp
    headers:
      Authorization: "Bearer ${FREEFALL_MCP_TOKEN}"
    env_keys: [FREEFALL_MCP_TOKEN]
    enabled: true
    timeout: 300
```

`env_keys` tells Goose to resolve `FREEFALL_MCP_TOKEN` from its environment or secret store instead of writing the token into `config.yaml`.

## Claude Code, Cursor

See the short setups in the [README](README.md#use-it-from-other-agents-mcp). Both use the local setup above.

## MCP Registry

`server.json` at the repository root is the manifest for `io.github.walidboulanouar/freefall`, using the registry schema dated 2025-12-11. Its `version` is the Freefall release the entry describes — currently `0.3.0`, matching the `freefall mcp` command shipped in the v0.3.0 GitHub release — so it must be bumped with each release. It intentionally has `websiteUrl` but no `packages` or `remotes`: there is no install-from-registry path. A user installs Freefall itself first (a release binary or a source build, per the [README](README.md)), then connects `freefall mcp` with one of the setups above. `freefall mcp --http` is loopback-only rather than a public endpoint. `tests/test_mcp_server_json.py` validates it offline against the pinned schema.

A maintainer can publish it with the official `mcp-publisher` tool: run `mcp-publisher login github`, then `mcp-publisher publish` from the repository root. GitHub authentication covers the `io.github.walidboulanouar` namespace. If Freefall later gets a package or public remote endpoint, replace the `websiteUrl`-only entry with `packages` or `remotes` and the ownership marker required for that package type.
