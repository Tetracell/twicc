"""The ACP peer, against an in-memory agent."""

from __future__ import annotations

import asyncio

import orjson
import pytest

from twicc.providers.antigravity.acp import METHOD_NOT_FOUND, AcpClosed, AcpError, AcpPeer


class FakeAgent:
    """The agent side: what the peer wrote, and a way to talk back."""

    def __init__(self):
        self.reader = asyncio.StreamReader()
        self.sent: asyncio.Queue = asyncio.Queue()

    def write(self, data: bytes) -> None:
        self.sent.put_nowait(orjson.loads(data))

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        pass

    def say(self, message: dict) -> None:
        self.reader.feed_data(orjson.dumps({"jsonrpc": "2.0", **message}) + b"\n")

    async def received(self) -> dict:
        return await asyncio.wait_for(self.sent.get(), 1)


def connect(on_request=None, notes=None):
    agent = FakeAgent()

    async def refuse(method, params):
        raise NotImplementedError

    peer = AcpPeer(
        agent.reader, agent,
        on_notification=lambda method, params: (notes if notes is not None else []).append((method, params)),
        on_request=on_request or refuse,
    )
    peer.start()
    return agent, peer


@pytest.mark.asyncio
async def test_a_request_gets_its_own_answer_and_errors_are_raised():
    agent, peer = connect()
    first = asyncio.create_task(peer.request("a", {}))
    second = asyncio.create_task(peer.request("b", {}))
    one, two = await agent.received(), await agent.received()
    agent.say({"id": two["id"], "error": {"code": -1, "message": "no"}})
    agent.say({"id": one["id"], "result": {"ok": True}})
    assert await first == {"ok": True}
    with pytest.raises(AcpError, match="no"):
        await second
    await peer.close()


@pytest.mark.asyncio
async def test_notifications_arrive_in_order_and_noise_is_ignored():
    notes: list = []
    agent, peer = connect(notes=notes)
    agent.reader.feed_data(b"not json\n[1]\n")
    agent.say({"method": "session/update", "params": {"n": 1}})
    agent.say({"method": "session/update", "params": {"n": 2}})
    pending = asyncio.create_task(peer.request("x", {}))
    message = await agent.received()
    agent.say({"id": message["id"], "result": {}})
    await pending
    assert [params["n"] for _, params in notes] == [1, 2]
    await peer.close()


@pytest.mark.asyncio
async def test_a_waiting_agent_request_does_not_block_reading():
    answer = asyncio.Event()

    async def ask(method, params):
        await answer.wait()
        return {"outcome": {"outcome": "selected", "optionId": "allow"}}

    agent, peer = connect(on_request=ask)
    agent.say({"id": 7, "method": "session/request_permission", "params": {}})
    pending = asyncio.create_task(peer.request("x", {}))
    message = await agent.received()
    agent.say({"id": message["id"], "result": 1})
    assert await asyncio.wait_for(pending, 1) == 1  # read while the permission is still open
    answer.set()
    reply = await agent.received()
    assert reply["id"] == 7 and reply["result"]["outcome"]["optionId"] == "allow"
    await peer.close()


@pytest.mark.asyncio
async def test_an_unsupported_agent_request_is_refused():
    agent, peer = connect()
    agent.say({"id": 1, "method": "fs/read_text_file", "params": {}})
    assert (await agent.received())["error"]["code"] == METHOD_NOT_FOUND
    await peer.close()


@pytest.mark.asyncio
async def test_the_end_of_the_stream_fails_what_waits():
    agent, peer = connect()
    pending = asyncio.create_task(peer.request("session/prompt", {}))
    await agent.received()
    agent.reader.feed_eof()
    with pytest.raises(AcpClosed):
        await asyncio.wait_for(pending, 1)
    assert peer.closed
    with pytest.raises(AcpClosed):
        await peer.request("x", {})
    await peer.close()
