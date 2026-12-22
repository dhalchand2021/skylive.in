# Connect Antigravity to Freefall (MCP)

Freefall exposes [nine MCP tools](README.md#use-it-from-other-agents-mcp): `freefall_observe`, `freefall_run_task`, `freefall_task_status`, `freefall_tasks`, `freefall_act`, `freefall_point`, `freefall_decide`, `freefall_stop`, and `freefall_set_mode`.

Tested on macOS 27.2.1 (Apple Silicon) against **Antigravity 2.41.3** (`agy` CLI **1.5.28**), with both Antigravity and Freefall running on the same Mac. In this release, `Antigravity.app` and `agy` share `~/.gemini/config/mcp_config.json`.

Every command goes through Freefall's safety gate in the active session's mode (confirmations still apply, `Esc` twice stops a run, password fields are never read, and Drive requires consent in the app). Run `freefall serve` with the app connected so MCP drives the app through the same brain; with no app connected, `freefall mcp` captures the screen itself and runs in dry-run only. Only connect clients you trust.

> Note: Choose **one** transport (stdio or Streamable HTTP) and merge it into `~/.gemini/config/mcp_config.json`. Legacy HTTP+SSE is not supported. Start a new conversation (or refresh MCP servers under **Additional Options (...) > MCP Servers**) after editing the config.

## Stdio (recommended)

Antigravity starts and stops `freefall mcp` for you, so you do not need to store an HTTP token. If `freefall` is not on the path Antigravity uses, replace `freefall` with the full path from `command -v freefall` (for example `/absolute/path/to/freefall`).

With the `agy` CLI (flags must come before the server name):

```bash
agy mcp add freefall freefall mcp
```

Or add the entry directly to `~/.gemini/config/mcp_config.json`:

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

Pass any required provider keys via `-e KEY=VALUE` on `agy mcp add` or an `"env"` object in `mcp_config.json`.

## Streamable HTTP (loopback with token)

Use this when you want to start `freefall mcp` yourself. Keep the server bound to `127.0.0.1` (non-loopback addresses are rejected) and use a random token of at least 32 printable ASCII characters with no spaces:

```bash
export FREEFALL_MCP_TOKEN="$(openssl rand -hex 32)"
freefall mcp --http 127.0.0.1:8766 &
freefall_mcp_pid=$!
```

Add the server with `agy` (note that `agy mcp add --type http` writes the `serverUrl` key; editing `mcp_config.json` with `url` also works):

```bash
agy mcp add --type http --header "Authorization: Bearer $FREEFALL_MCP_TOKEN" freefall http://127.0.0.1:8766/mcp
```

Or merge into `~/.gemini/config/mcp_config.json` (replace `<token>` with your `FREEFALL_MCP_TOKEN` and keep it out of shared repos and logs):

```json
{
  "mcpServers": {
    "freefall": {
      "url": "http://127.0.0.1:8766/mcp",
      "headers": {
        "Authorization": "Bearer <token>"
      }
    }
  }
}
```

After testing, stop the server and clear the shell variable:

```bash
kill "$freefall_mcp_pid"
unset FREEFALL_MCP_TOKEN freefall_mcp_pid
```

## Verify and remove

Check that the entry is registered and enabled:

```bash
agy mcp list
```

Open a new session (or check **Additional Options (...) > MCP Servers** in the app) and confirm all nine `freefall_*` tools are listed before invoking any of them.

To remove the server:

```bash
agy mcp remove freefall
```
