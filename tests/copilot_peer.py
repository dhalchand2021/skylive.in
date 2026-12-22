"""Offline Copilot CLI peer. Deliberately sends text before the send acknowledgement."""

import json
import sys
import time


def write(**msg):
    body = json.dumps({"jsonrpc": "2.0", **msg}).encode()
    sys.stdout.buffer.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
    sys.stdout.buffer.flush()


def event(kind, **data):
    write(method="session.event", params={"sessionId": "s", "event": {"type": kind, "data": data}})


def main(mode, log):
    model = {"id": "vision", "capabilities": {"supports": {"vision": mode != "text"}}}
    available = [model]
    if mode == "catalog":
        available += [
            dict(model, id="auto"),
            dict(model, id="off", policy={"state": "disabled"}),
            {"id": "text"},
            dict(model, id="vision-2", name="Vision Two"),
        ]
    responses = {
        "connect": {"protocolVersion": 2 if mode == "old" else 3},
        "auth.getStatus": {
            "isAuthenticated": mode != "signed-out",
            "login": "example_user",
            "statusMessage": "private detail",
        },
        "models.list": {"models": [] if mode == "missing-model" else available},
        "session.create": {"sessionId": "s", "modelState": {"modelId": "other" if mode == "switch" else "vision"}},
        # Copilot CLI lists the bundled servers once they are turned off for the session.
        "session.mcp.disable": {},
        "session.mcp.list": {
            "servers": [
                {"name": "github-mcp-server", "status": "connected" if mode == "mcp-on" else "disabled"},
                {"name": "githubiq", "status": "disabled"},
            ],
            "host": {"clients": [], "pendingConnections": []},
        },
        "session.tools.initializeAndValidate": {},
        "session.tools.getCurrentMetadata": {"tools": ["shell"] if mode == "tools" else []},
    }
    source = sys.stdin.buffer
    while header := source.readline():
        size = int(header.split(b":")[1])
        assert source.readline() == b"\r\n"
        req = json.loads(source.read(size))
        with open(log, "a", encoding="utf-8") as out:
            print(json.dumps(req), file=out)
        if mode == "mcp-old" and req["method"] == "session.mcp.disable":
            write(id=req["id"], error={"message": "private detail"})
            continue
        if mode == "catalog-error" and req["method"] == "models.list":
            write(id=req["id"], error={"message": "private detail"})
            continue
        if req["method"] != "session.send":
            write(id=req["id"], result=responses[req["method"]])
            continue
        if mode == "permission":
            event("permission.requested")
        elif mode == "tool":
            event("tool.execution_start")
        elif mode == "error":
            write(id=req["id"], error={"message": "private detail"})
        elif mode == "malformed":
            print("Content-Length: invalid\r\n\r\n", end="", flush=True)
        elif mode == "request":
            write(id=42, method="userInput.request", params={})
        # MCP loads lazily on the first send, as in Copilot CLI 1.0.
        if mode == "mcp-late":  # a server Freefall did not know to turn off
            event("session.mcp_server_status_changed", serverName="new-builtin", status="pending")
        elif mode == "mcp-tools":
            event("session.mcp_server_tools_loaded", serverName="github-mcp-server", toolCount=6)
        event(
            "session.mcp_servers_loaded",
            servers=[{"name": "github-mcp-server", "status": "disabled"}, {"name": "githubiq", "status": "disabled"}],
        )
        event("assistant.reasoning_delta", deltaContent="private detail")
        event("model.call_start", turnId="0")
        # Shapes seen from Copilot CLI 1.0 with GPT models: command lines in a
        # "commentary" message, in the "final_answer", or split across both.
        if mode in ("commentary", "empty-final", "done-final"):
            event("assistant.message_start", messageId="c", phase="commentary")
            event("assistant.message_delta", messageId="c", deltaContent="click 1 2")
            event("assistant.message", messageId="c", phase="commentary", content="click 1 2")
            event("assistant.message_start", messageId="a", phase="final_answer")
        if mode == "whole":  # no deltas: only completed messages
            write(id=req["id"], result={"messageId": "u"})
            event("assistant.message", messageId="c", phase="commentary", content="click 1 2")
            event("assistant.message", messageId="a", phase="final_answer", content='open "Safari"\n')
            event("session.idle")
            continue
        if mode == "empty-final":
            write(id=req["id"], result={"messageId": "u"})
            event("assistant.message", messageId="a", phase="final_answer", content="")
            event("session.idle")
            continue
        if mode == "done-final":
            write(id=req["id"], result={"messageId": "u"})
            event("assistant.message_delta", messageId="a", deltaContent='done "Opened"')
            event("assistant.message", messageId="a", phase="final_answer", content='done "Opened"')
            event("session.idle")
            continue
        event("assistant.message_delta", messageId="a", deltaContent="open ")
        if mode == "hang":
            time.sleep(30)
        write(id=req["id"], result={"messageId": "u"})
        event("assistant.message_delta", messageId="a", deltaContent='"Safari"\n')
        if mode == "second":  # a retried model call would replay the turn
            event("model.call_start", turnId="0")
            event("assistant.message_delta", messageId="b", deltaContent='open "Safari"\n')
        # The completed message can carry a new id (seen with Copilot CLI 1.0).
        final_id = "renamed" if mode in ("renamed", "commentary") else "a"
        event("assistant.message", messageId=final_id, phase="final_answer", content='open "Safari"\n')
        event("session.idle")


if __name__ == "__main__":
    main(*sys.argv[1:])
