# MCP client setups

`freefall mcp` serves MCP over stdio. These configs are for clients beyond the Claude Code, Codex and Cursor examples in the [README](README.md#use-it-from-other-agents-mcp). Every client gets the same tools through the same safety gate: dry-run only without a connected app, and sends, deletes, purchases and credentials still ask first.

Put your provider keys in the environment the server starts in. If a client cannot find `freefall`, use the full path from `command -v freefall`.

For HTTP, set `FREEFALL_MCP_TOKEN` to a random secret generated with `openssl rand -hex 32`, start `freefall mcp --http 127.0.0.1:8766`, and send `Authorization: Bearer <token>` on every request to `http://127.0.0.1:8766/mcp`.

Each client section below follows that client's documented config shape. None of these six clients was run against a named release here, so no tested version is listed.

## Claude Desktop and Windsurf

Claude Desktop (`claude_desktop_config.json`) and Windsurf (`~/.codeium/windsurf/mcp_config.json`) share the same shape as Cursor. Client version: not verified.

```json
{ "mcpServers": { "freefall": { "command": "freefall", "args": ["mcp"] } } }
```

## VS Code

`.vscode/mcp.json`. Client version: not verified.

```json
{ "servers": { "freefall": { "type": "stdio", "command": "freefall", "args": ["mcp"] } } }
```

A client that speaks streamable HTTP can use the HTTP server instead. VS Code expands `${env:FREEFALL_MCP_TOKEN}` from the environment it was started with, so start VS Code from a shell where that variable is set. If a client sends that reference as the header text, replace the header value with `Bearer` followed by the token.

```json
{ "servers": { "freefall": { "type": "http", "url": "http://127.0.0.1:8766/mcp",
    "headers": { "Authorization": "Bearer ${env:FREEFALL_MCP_TOKEN}" } } } }
```

## Zed

`~/.config/zed/settings.json`. Client version: not verified.

```json
{ "context_servers": { "freefall": { "command": { "path": "freefall", "args": ["mcp"] } } } }
```

## Goose

`~/.config/goose/config.yaml`. Client version: not verified.

```yaml
extensions:
  freefall:
    type: stdio
    cmd: freefall
    args: ["mcp"]
    enabled: true
```

## Continue

`~/.continue/config.yaml`. Client version: not verified.

```yaml
mcpServers:
  - name: freefall
    command: freefall
    args: ["mcp"]
```
