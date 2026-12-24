"""A stand-in for ``agy acp``: the prompt text chooses what the turn does."""

import json
import sys


def send(message):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
    sys.stdout.flush()


def receive():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    return json.loads(line)


CONFIG = {"model": "gemini-helium", "thought_level": "high", "mode": "default"}
# Every value set, in order: the test reads it back with the prompt "config".
CHANGES = []
# The mcpServers list passed to session/new or session/load.
MCP_SERVERS = []


def config_options():
    return [{"id": key, "currentValue": value} for key, value in CONFIG.items()]


while True:
    message = receive()
    method, request_id = message.get("method"), message.get("id")
    if method == "session/new":
        MCP_SERVERS[:] = message.get("params", {}).get("mcpServers") or []
        send({"id": request_id, "result": {"sessionId": "conversation-1", "configOptions": config_options()}})
    elif method == "initialize":
        send({"id": request_id, "result": {}})
    elif method == "session/load":
        MCP_SERVERS[:] = message.get("params", {}).get("mcpServers") or []
        send({"id": request_id, "result": {"configOptions": config_options()}})
    elif method == "session/set_config_option":
        params = message["params"]
        if params["value"] == "unknown":
            send({"id": request_id, "error": {"code": -32602, "message": "Unknown model ID: unknown"}})
            continue
        CONFIG[params["configId"]] = params["value"]
        CHANGES.append([params["configId"], params["value"]])
        send({"id": request_id, "result": {"configOptions": config_options()}})
    elif method == "session/prompt":
        text = message["params"]["prompt"][0]["text"]
        stop_reason = "end_turn"
        if text == "config":
            send({"id": request_id, "error": {"code": 1, "message": json.dumps(CHANGES)}})
            continue
        if text == "mcp_servers":
            send({"id": request_id, "error": {"code": 1, "message": json.dumps(MCP_SERVERS)}})
            continue
        if text == "die":
            sys.exit(1)
        if text == "wait":
            while receive().get("method") != "session/cancel":
                pass
            stop_reason = "cancelled"
        if text.startswith("permission"):
            send({"id": 900, "method": "session/request_permission", "params": {
                "toolCall": {"name": "run_command", "rawInput": {"CommandLine": "ls"}},
                "options": [{"optionId": "allow"}, {"optionId": "deny"}],
            }})
            outcome = receive()["result"]["outcome"]
            # The answer comes back as the error text, where the test can read it.
            send({"id": request_id, "error": {"code": 1, "message": json.dumps(outcome, sort_keys=True)}})
            continue
        send({"id": request_id, "result": {"stopReason": stop_reason}})
