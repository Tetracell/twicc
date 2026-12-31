"""One ``agy acp`` child process and the ACP session it holds."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from twicc.providers.antigravity.acp import STREAM_LIMIT, AcpPeer
from twicc.providers.antigravity.bin import build_acp_command

if TYPE_CHECKING:
    from twicc.providers.helpers import AgentSettings

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
# Opening a session includes ``agy``'s own start-up and sign-in check.
OPEN_TIMEOUT = 90.0
EXIT_TIMEOUT = 3.0
CONFIG_TIMEOUT = 30.0
# ACP option id → agent setting. The model goes first: it can change what the others offer.
CONFIG_OPTIONS = (("model", "selected_model"), ("thought_level", "effort"), ("mode", "permission_mode"))


def _twicc_mcp_servers(token_session_id: str | None) -> list[dict[str, Any]]:
    """The ACP HTTP entry for TwiCC's built-in MCP server, or empty when disabled."""
    if not token_session_id:
        return []
    from twicc.mcp import mcp_base_url, mcp_enabled
    from twicc.mcp.identity import mint_session_token

    if not mcp_enabled():
        return []
    return [{
        "type": "http",
        "name": "twicc",
        "url": mcp_base_url(),
        "headers": [{"name": "Authorization", "value": f"Bearer {mint_session_token(token_session_id)}"}],
    }]


class AcpConnection:
    """Spawn ``agy acp``, then open or load one session on it.

    The owner sets ``on_update`` and ``on_permission`` once it exists; until then updates are
    dropped (``session/load`` replays history, which the transcript already holds).
    """

    def __init__(self) -> None:
        self.process: asyncio.subprocess.Process | None = None
        self.peer: AcpPeer | None = None
        self.on_update: Callable[[dict], None] | None = None
        self.on_permission: Callable[[dict], Awaitable[dict]] | None = None
        self._stderr_tail: deque[str] = deque(maxlen=20)
        self._stderr_task: asyncio.Task | None = None
        self._config: dict[str, str] = {}

    async def open(self, cwd: str, session_id: str | None = None, *, mcp_session_id: str | None = None) -> str:
        """Start the process and return the id of the new session, or of the loaded ``session_id``."""
        command = await asyncio.to_thread(build_acp_command)
        self.process = await asyncio.create_subprocess_exec(
            *command.args, cwd=cwd, env=command.env, limit=STREAM_LIMIT,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        self._stderr_task = asyncio.create_task(self._drain_stderr(), name="antigravity-acp-stderr")
        self.peer = AcpPeer(
            self.process.stdout, self.process.stdin,
            on_notification=self._notification, on_request=self._request,
        )
        self.peer.start()
        await self.peer.request(
            "initialize", {"protocolVersion": PROTOCOL_VERSION, "clientCapabilities": {}}, timeout=OPEN_TIMEOUT,
        )
        params: dict[str, Any] = {
            "cwd": cwd,
            "mcpServers": _twicc_mcp_servers(mcp_session_id or session_id),
        }
        if session_id is None:
            result = await self.peer.request("session/new", params, timeout=OPEN_TIMEOUT)
            self._read_config(result)
            return result["sessionId"]
        self._read_config(
            await self.peer.request("session/load", {"sessionId": session_id, **params}, timeout=OPEN_TIMEOUT)
        )
        return session_id

    async def apply_settings(self, session_id: str, settings: AgentSettings) -> None:
        """Set the options of the session that differ from ``settings``; ``None`` leaves one as it is."""
        for config_id, field in CONFIG_OPTIONS:
            value = getattr(settings, field)
            if value is None or self._config.get(config_id) == value:
                continue
            self._read_config(await self.peer.request(
                "session/set_config_option",
                {"sessionId": session_id, "configId": config_id, "value": value}, timeout=CONFIG_TIMEOUT,
            ))

    def _read_config(self, result: dict | None) -> None:
        for option in (result or {}).get("configOptions") or ():
            self._config[option["id"]] = option.get("currentValue")

    @property
    def pid(self) -> int | None:
        process = self.process
        return process.pid if process is not None and process.returncode is None else None

    def stderr_tail(self) -> str:
        return "\n".join(self._stderr_tail)

    async def close(self) -> bool:
        """Close the connection and wait for the process to leave; ``False`` if it is still running."""
        if self.peer is not None:
            await self.peer.close()
        if self.process is None:
            return True
        try:
            await asyncio.wait_for(self.process.wait(), EXIT_TIMEOUT)
        except TimeoutError:
            return False
        return True

    async def _drain_stderr(self) -> None:
        # An unread pipe would block ``agy`` once full.
        try:
            while line := await self.process.stderr.readline():
                text = line.decode(errors="replace").rstrip()
                self._stderr_tail.append(text)
                logger.debug("agy: %s", text)
        except ValueError:  # a line over the stream limit
            logger.debug("agy: unreadable stderr output")

    def _notification(self, method: str, params: dict) -> None:
        if method == "session/update" and self.on_update is not None:
            self.on_update(params)

    async def _request(self, method: str, params: dict) -> dict:
        if method == "session/request_permission" and self.on_permission is not None:
            return await self.on_permission(params)
        raise NotImplementedError(method)
