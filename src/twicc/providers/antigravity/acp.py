"""A minimal ACP peer: JSON-RPC 2.0, one JSON object per line, over ``agy acp``'s stdio.

Both sides send requests: TwiCC calls ``initialize`` / ``session/*``, and ``agy`` calls
``session/request_permission``. A request from the agent can wait for a person, so each one
runs in its own task and never holds up the reading. Notifications are handled inline, in order.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
from typing import Any, Awaitable, Callable

import orjson

logger = logging.getLogger(__name__)

# One line can carry a whole tool output; asyncio's default line limit (64 KiB) is too small.
STREAM_LIMIT = 32 * 1024 * 1024

METHOD_NOT_FOUND = -32601
INTERNAL_ERROR = -32603


class AcpError(Exception):
    """The agent answered a request with an error."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"{message} (code {code})")
        self.code = code
        self.message = message


class AcpClosed(Exception):
    """The connection ended: nothing more will be answered."""


class AcpPeer:
    """One JSON-RPC connection. ``on_request`` returns the result object of an agent request."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        on_notification: Callable[[str, dict], None],
        on_request: Callable[[str, dict], Awaitable[dict]],
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._on_notification = on_notification
        self._on_request = on_request
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self._handlers: set[asyncio.Task] = set()
        self._closed = False
        self._read_task: asyncio.Task | None = None

    def start(self) -> None:
        self._read_task = asyncio.create_task(self._read_loop(), name="antigravity-acp-read")

    @property
    def closed(self) -> bool:
        return self._closed

    async def request(self, method: str, params: dict, *, timeout: float | None = None) -> Any:
        """Call ``method`` and return its result. Raises :class:`AcpError`, :class:`AcpClosed` or ``TimeoutError``."""
        return await asyncio.wait_for(await self.start_request(method, params), timeout)

    async def start_request(self, method: str, params: dict) -> asyncio.Future:
        """Send a request and return the future of its result: what is sent next reaches the agent after it."""
        if self._closed:
            raise AcpClosed(method)
        request_id = next(self._ids)
        future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        future.add_done_callback(lambda done: self._forget(request_id, done))
        try:
            await self._send({"id": request_id, "method": method, "params": params})
        except BaseException:
            future.cancel()
            raise
        return future

    def _forget(self, request_id: int, future: asyncio.Future) -> None:
        self._pending.pop(request_id, None)
        if not future.cancelled():
            future.exception()  # a failure nobody waits for any more is not worth a warning

    async def notify(self, method: str, params: dict) -> None:
        if self._closed:
            raise AcpClosed(method)
        await self._send({"method": method, "params": params})

    async def close(self) -> None:
        """Stop reading, fail what is waiting and close the agent's stdin."""
        if self._read_task is not None:
            self._read_task.cancel()
            await asyncio.gather(self._read_task, return_exceptions=True)
        self._shutdown()
        await asyncio.gather(*self._handlers, return_exceptions=True)
        self._writer.close()

    async def _send(self, message: dict) -> None:
        self._writer.write(orjson.dumps({"jsonrpc": "2.0", **message}) + b"\n")
        try:
            await self._writer.drain()
        except ConnectionError as error:
            raise AcpClosed(str(error)) from error

    async def _read_loop(self) -> None:
        try:
            while line := await self._reader.readline():
                self._dispatch(line)
        except (ConnectionError, ValueError) as error:  # ValueError: a line over STREAM_LIMIT
            logger.warning("Antigravity ACP connection lost: %s", error)
        finally:
            self._shutdown()

    def _dispatch(self, line: bytes) -> None:
        try:
            message = orjson.loads(line)
        except orjson.JSONDecodeError:
            logger.debug("Antigravity ACP: ignoring a non-JSON line: %r", line[:200])
            return
        if not isinstance(message, dict):
            return
        method = message.get("method")
        if method is None:
            self._resolve(message)
        elif "id" in message:
            task = asyncio.create_task(self._answer(message["id"], method, message.get("params") or {}))
            self._handlers.add(task)
            task.add_done_callback(self._handlers.discard)
        else:
            try:
                self._on_notification(method, message.get("params") or {})
            except Exception:
                logger.exception("Antigravity ACP: the handler of %s failed", method)

    def _resolve(self, message: dict) -> None:
        future = self._pending.get(message.get("id"))
        if future is None or future.done():
            return
        error = message.get("error")
        if error is not None:
            future.set_exception(AcpError(error.get("code", INTERNAL_ERROR), error.get("message", "")))
        else:
            future.set_result(message.get("result"))

    async def _answer(self, request_id: Any, method: str, params: dict) -> None:
        try:
            reply: dict = {"result": await self._on_request(method, params)}
        except NotImplementedError:
            reply = {"error": {"code": METHOD_NOT_FOUND, "message": f"unsupported method {method}"}}
        except Exception:
            logger.exception("Antigravity ACP: the handler of %s failed", method)
            reply = {"error": {"code": INTERNAL_ERROR, "message": "the client failed to answer"}}
        if not self._closed:
            try:
                await self._send({"id": request_id, **reply})
            except AcpClosed:
                pass

    def _shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        for future in list(self._pending.values()):
            if not future.done():
                future.set_exception(AcpClosed("the agent closed the connection"))
        for task in self._handlers:
            task.cancel()
