"""One ``agy acp`` child process and the ACP session it holds."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import Any, Awaitable, Callable

from twicc.providers.antigravity.acp import STREAM_LIMIT, AcpPeer
from twicc.providers.antigravity.bin import build_acp_command

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
# Opening a session includes ``agy``'s own start-up and sign-in check.
OPEN_TIMEOUT = 90.0
EXIT_TIMEOUT = 3.0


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

    async def open(self, cwd: str, session_id: str | None = None) -> str:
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
        params: dict[str, Any] = {"cwd": cwd, "mcpServers": []}
        if session_id is None:
            result = await self.peer.request("session/new", params, timeout=OPEN_TIMEOUT)
            return result["sessionId"]
        await self.peer.request("session/load", {"sessionId": session_id, **params}, timeout=OPEN_TIMEOUT)
        return session_id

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
