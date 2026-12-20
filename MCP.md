# MCP client setups

`freefall mcp` serves MCP over stdio. These configs are for clients beyond the Claude Code, Codex and Cursor examples in the [README](README.md#use-it-from-other-agents-mcp). Every client gets the same tools through the same safety gate: dry-run only without a connected app, and sends, deletes, purchases and credentials still ask first.

Put your provider keys in the environment the server starts in. If a client cannot find `freefall`, use the full path from `command -v freefall`.

For HTTP, set `FREEFALL_MCP_TOKEN` to a random secret generated with `openssl rand -hex 32`, start `freefall mcp --http 127.0.0.1:8766`, and send `Authorization: Bearer <token>` on every request to `http://127.0.0.1:8766/mcp`.

## Claude Desktop and Windsurf

Claude Desktop (`claude_desktop_config.json`) and Windsurf (`~/.codeium/windsurf/mcp_config.json`) share the same shape as Cursor:

```json
{ "mcpServers": { "freefall": { "command": "freefall", "args": ["mcp"] } } }
```

## VS Code

`.vscode/mcp.json`:

```json
{ "servers": { "freefall": { "type": "stdio", "command": "freefall", "args": ["mcp"] } } }
```

A client that speaks streamable HTTP can use the HTTP server instead. VS Code:

```json
{ "servers": { "freefall": { "type": "http", "url": "http://127.0.0.1:8766/mcp",
    "headers": { "Authorization": "Bearer <FREEFALL_MCP_TOKEN>" } } } }
```

## Zed

`~/.config/zed/settings.json`:

```json
{ "context_servers": { "freefall": { "command": { "path": "freefall", "args": ["mcp"] } } } }
```

## Goose

`~/.config/goose/config.yaml`:

```yaml
extensions:
  freefall:
    type: stdio
    cmd: freefall
    args: ["mcp"]
    enabled: true
```

## Continue

`~/.continue/config.yaml`:

```yaml
mcpServers:
  - name: freefall
    command: freefall
    args: ["mcp"]
```
