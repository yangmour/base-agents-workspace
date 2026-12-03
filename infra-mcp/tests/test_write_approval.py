import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from mcp import types
from mcp.shared.memory import create_connected_server_and_client_session as connect

from infra_mcp import approval
from infra_mcp.mysql_service import MySQLService
from infra_mcp.server import build_server


@pytest.fixture
def mysql_server(tmp_path, monkeypatch):
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps({"profiles": {"mysql": {"demo": {
        "permissions": {"read": True}, "allow_after_approval": ["create", "update", "delete"]
    }}}}))
    calls = []
    def execute(self, profile, operation, arguments):
        calls.append((operation, arguments))
        return {"called": operation}
    monkeypatch.setattr(MySQLService, "execute", execute)
    return build_server("mysql", path), calls, path


@pytest.mark.parametrize("action", ["create", "update", "delete"])
def test_mac_write_approval_is_per_call(mysql_server, monkeypatch, action):
    server, calls, _ = mysql_server
    operation = {"create": "insert_row", "update": "update_row", "delete": "delete_row"}[action]
    prompt = AsyncMock(side_effect=[False, True, False, TimeoutError(), OSError()])
    monkeypatch.setattr(approval, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(approval, "desktop_approval", prompt)
    async def exercise():
        async with connect(server) as client:
            data = {"connection": "demo", "operation": operation, "arguments": {"name": "sample"}}
            assert not (await client.call_tool("read", {**data, "operation": "list_tables"})).isError
            assert (await client.call_tool("read", data)).isError
            prompt.assert_not_called()
            for error in [True, False, True, True, True]:
                assert (await client.call_tool(action, data)).isError == error
            assert prompt.await_count == 5
            assert action in prompt.await_args.args[0] and "sample" in prompt.await_args.args[0]
    asyncio.run(exercise())
    assert [op for op, args in calls] == ["list_tables", operation]


def test_profile_changed_during_confirmation_never_executes(mysql_server, monkeypatch):
    server, calls, path = mysql_server
    async def approve(message):
        data = json.loads(path.read_text())
        data["profiles"]["mysql"]["demo"]["host"] = "changed"
        path.write_text(json.dumps(data))
        return True
    monkeypatch.setattr(approval, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(approval, "desktop_approval", approve)
    async def exercise():
        async with connect(server) as client:
            result = await client.call_tool("delete", {"connection": "demo", "operation": "delete_row"})
            assert result.isError and "approval_expired" in result.content[0].text
    asyncio.run(exercise())
    assert not calls


def test_remote_form_requires_an_explicit_true_per_call(mysql_server, monkeypatch):
    server, calls, _ = mysql_server
    monkeypatch.setattr(approval, "sys", SimpleNamespace(platform="linux"))
    replies = iter([("decline", None), ("cancel", None), ("accept", {}), ("accept", {"allow_once": "true"}),
                    ("accept", {"allow_once": False}), ("accept", {"allow_once": True}), ("cancel", None)])
    async def decide(ctx, params):
        assert params.requestedSchema["required"] == ["allow_once"]
        action, content = next(replies)
        return types.ElicitResult(action=action, content=content)
    async def exercise():
        data = {"connection": "demo", "operation": "delete_row", "arguments": {"name": "one", "approved": True}}
        async with connect(server) as client:
            result = await client.call_tool("delete", data)
            assert result.isError and "approval_required" in result.content[0].text
        async with connect(server, elicitation_callback=decide) as client:
            for error in [True, True, True, True, True, False, True]:
                assert (await client.call_tool("delete", data)).isError == error
    asyncio.run(exercise())
    assert len(calls) == 1


def test_concurrent_approvals_and_cancellation_are_isolated(mysql_server, monkeypatch):
    server, calls, _ = mysql_server
    monkeypatch.setattr(approval, "sys", SimpleNamespace(platform="darwin"))
    async def exercise():
        pending = asyncio.Event()
        cancelled = asyncio.Event()
        async def decide(message):
            if '"first"' in message:
                pending.set()
                try:
                    await asyncio.Future()
                finally:
                    cancelled.set()
            return '"second"' in message
        monkeypatch.setattr(approval, "desktop_approval", decide)
        async with connect(server) as client:
            def delete(key):
                return client.call_tool("delete", {"connection": "demo", "operation": "delete_row",
                                                   "arguments": {"name": key}})
            first = asyncio.create_task(delete("first"))
            await asyncio.wait_for(pending.wait(), 2)
            assert not (await delete("second")).isError
            # Disconnect while one request is still waiting for a decision.
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
        await asyncio.wait_for(cancelled.wait(), 2)
    asyncio.run(exercise())
    assert calls == [("delete_row", {"name": "second"})]
