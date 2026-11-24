import json
from pathlib import Path

import pytest

from http_util import HttpRequest
from logging_util import set_log_sink
from mail import MailClient
from protocol import BUILD, handle_request

TOKEN = "a" * 40
ROOT = Path(__file__).resolve().parents[2]


def _request(method, payload=None, headers=None, url="https://mcp.example/mcp"):
    base = {
        "content-type": "application/json",
        "accept": "application/json, text/event-stream",
        "authorization": f"Bearer {TOKEN}",
    }
    if headers:
        base.update({key.lower(): value for key, value in headers.items()})
    body = b"" if payload is None else json.dumps(payload).encode()
    return HttpRequest(method, url, base, body)


async def _rpc(method, params=None, client=None, headers=None, env=None):
    message = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        message["params"] = params
    async def factory(_env):
        return client
    return await handle_request(_request("POST", message, headers), env or {"MCP_AUTH_TOKEN": TOKEN}, factory)


def test_catalog_matches_the_packaged_skill_schema():
    packaged = json.loads((ROOT / "skills/xjtlu-mail/references/tools.json").read_text())
    from tool_catalog import CATALOG
    assert CATALOG == packaged


@pytest.mark.asyncio
async def test_auth_and_origin_checks_precede_mailbox_calls():
    denied = await _rpc("tools/list", {}, None, {"authorization": "wrong"})
    assert denied.status == 401
    forbidden = await _rpc("tools/list", {}, None, {"origin": "https://evil.test"})
    assert forbidden.status == 403
    missing = await handle_request(_request("POST", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, {"authorization": ""}), {})
    assert missing.status == 503


@pytest.mark.asyncio
async def test_initialize_tools_and_folder_stats_call_path():
    init = await _rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})
    assert init.status == 200
    body = init.json()
    assert body["result"]["serverInfo"]["name"] == "xjtlu-mail-mcp"
    assert body["result"]["protocolVersion"] == "2025-03-26"
    assert body["result"]["capabilities"]["tools"]["listChanged"] is True
    tools = (await _rpc("tools/list", {})).json()["result"]["tools"]
    assert len(tools) == 17
    assert tools[[tool["name"] for tool in tools].index("send_email")]["annotations"]["readOnlyHint"] is False
    calls = []

    class Session:
        cacheStatus = {"source": "login", "shared": False, "persisted": True, "restoreMs": 0}

        def canary(self):
            return "secret"

        async def request(self, url, method="GET", body=None, headers=None, follow=True, ua=None, timeout_ms=None):
            calls.append(json.loads(body))
            class Response:
                status = 200
                text = json.dumps({"Body": {"ResponseMessages": {"Items": [{"ResponseCode": "NoError", "Folders": [{"TotalCount": 3, "UnreadCount": 1}]}]}}})
            return Response()

    response = await _rpc("tools/call", {"name": "folder_stats", "arguments": {"folder": "inbox"}}, MailClient(Session()))
    result = response.json()["result"]
    assert response.status == 200 and "isError" not in result
    assert json.loads(result["content"][0]["text"])["folders"][0]["TotalCount"] == 3
    assert calls[0]["Body"]["FolderIds"][0]["Id"] == "inbox"
    assert result["_meta"]["sessionCache"]["source"] == "login"
    assert response.header("X-MCP-Build") == BUILD


@pytest.mark.asyncio
async def test_stateless_transport_rejects_stream_methods():
    for method in ("GET", "HEAD", "DELETE"):
        response = await handle_request(_request(method, headers={"authorization": f"Bearer {TOKEN}"}), {"MCP_AUTH_TOKEN": TOKEN})
        assert response.status == 405
        assert response.header("Allow") == "POST, OPTIONS"
        assert response.text() == ""


@pytest.mark.asyncio
async def test_writes_require_confirmation_and_reject_malformed_input():
    called = {"send": False}

    class Client:
        async def send(self, _args, _draft=False):
            called["send"] = True

    denied = await _rpc("tools/call", {"name": "send_email", "arguments": {"to": ["valid@example.com"], "subject": "hi", "body": "test"}}, Client())
    assert denied.json()["result"]["isError"] is True and called["send"] is False
    invalid = await _rpc("tools/call", {"name": "search_messages", "arguments": {"limit": -1}}, Client())
    assert invalid.json()["result"]["isError"] is True
    assert "confirm" in denied.json()["result"]["content"][0]["text"]


@pytest.mark.asyncio
async def test_send_defaults_and_explicit_empty_copies_are_valid():
    sent = {}

    class Client:
        async def send(self, args, draft=False):
            sent["args"] = args
            sent["draft"] = draft
            return {"ok": True}

    response = await _rpc("tools/call", {"name": "send_email", "arguments": {"to": ["valid@example.com"], "cc": [], "bcc": [], "subject": "hi", "body": "line1\nline2", "confirm": True}}, Client())
    assert "isError" not in response.json()["result"]
    assert sent["args"]["body_type"] == "Text" and sent["args"]["attachments"] == [] and sent["draft"] is False


@pytest.mark.asyncio
async def test_tool_exceptions_are_structured_and_redacted():
    logs = []
    set_log_sink(logs.append)

    class Client:
        async def stats(self, _args):
            raise RuntimeError("otpauth://totp?secret=JBSWY3DPEHPK3PXP Bearer supersecretpassword")

    try:
        response = await _rpc("tools/call", {"name": "folder_stats", "arguments": {"folder": "inbox"}}, Client())
    finally:
        set_log_sink(None)
    body = response.json()
    assert response.status == 200 and body["result"]["isError"] is True
    text = json.dumps(body)
    assert "JBSWY3DPEHPK3PXP" not in text and "supersecretpassword" not in text
    assert body["result"]["structuredContent"]["code"] == "INTERNAL"
    assert body["result"]["structuredContent"]["write_uncertain"] is True
    assert logs and "JBSWY3DPEHPK3PXP" not in "\n".join(logs) and "supersecretpassword" not in "\n".join(logs)


@pytest.mark.asyncio
async def test_all_17_examples_pass_schema_without_a_mailbox():
    examples = json.loads((ROOT / "skills/xjtlu-mail/references/examples.json").read_text())
    calls = []

    class Client:
        async def list(self, *args):
            calls.append(("list", args))
            return {"items": []}

        async def read(self, *args):
            calls.append(("read", args))
            return {"attachments": []}

        async def listFolders(self, *args):
            calls.append(("listFolders", args))
            return {"folders": []}

        async def stats(self, *args):
            calls.append(("stats", args))
            return {"folders": []}

        async def attachment(self, *args):
            calls.append(("attachment", args))
            return {}

        async def send(self, *args):
            calls.append(("send", args))
            return {"responses": []}

        async def reference(self, *args):
            calls.append(("reference", args))
            return {"responses": []}

        async def update(self, *args):
            calls.append(("update", args))
            return {"responses": []}

        async def move(self, *args):
            calls.append(("move", args))
            return {"responses": []}

        async def remove(self, *args):
            calls.append(("remove", args))
            return {"responses": []}

    live = (await _rpc("tools/list", {}, Client())).json()["result"]
    assert {item["tool"] for item in examples} == {tool["name"] for tool in live["tools"]}
    for example in examples:
        result = (await _rpc("tools/call", {"name": example["tool"], "arguments": example["arguments"]}, Client())).json()["result"]
        assert not result.get("isError"), example["tool"] + " " + json.dumps(result)
    assert len(calls) == 17
    assert next(call for call in calls if call[0] == "send" and len(call[1]) > 1)[1][1] is True


@pytest.mark.asyncio
async def test_notifications_ping_and_bad_json_match_streamable_http():
    note = await handle_request(_request("POST", {"jsonrpc": "2.0", "method": "notifications/initialized"}), {"MCP_AUTH_TOKEN": TOKEN})
    assert note.status == 202 and note.text() == ""
    ping = await _rpc("ping")
    assert ping.json()["result"] == {}
    bad = await handle_request(_request("POST", None), {"MCP_AUTH_TOKEN": TOKEN})
    # _request with None payload sends an empty body, which is invalid JSON.
    assert bad.status == 400 and bad.json()["error"]["code"] == -32700
    narrow = await handle_request(_request("POST", {"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"accept": "application/json"}), {"MCP_AUTH_TOKEN": TOKEN})
    assert narrow.status == 406
