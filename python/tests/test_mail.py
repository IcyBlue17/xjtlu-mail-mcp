import json

import pytest

from errors import MailError
from mail import MailClient, restriction


def _response(*items):
    class Response:
        status = 200
        text = json.dumps({"Body": {"ResponseMessages": {"Items": list(items)}}})
    return Response()


def _ok(**extra):
    return {"ResponseCode": "NoError", **extra}


def _fake(messages):
    calls = []

    class Session:
        def canary(self):
            return "secret"

        async def request(self, url, method="GET", body=None, headers=None, follow=True, ua=None, timeout_ms=None):
            calls.append({"url": url, **json.loads(body)})
            return messages.pop(0)

    return MailClient(Session()), calls


@pytest.mark.asyncio
async def test_title_pagination_returns_next_offset_and_final_page():
    client, calls = _fake([
        _response(_ok(RootFolder={"Items": [{"ItemId": {"Id": "1"}, "Subject": "Hi"}], "TotalItemsInView": 2, "IncludesLastItemInRange": False, "IndexedPagingOffset": 1})),
        _response(_ok(RootFolder={"Items": [], "TotalItemsInView": 2, "IncludesLastItemInRange": True})),
    ])
    args = {"folder": "inbox", "offset": 0, "limit": 1}
    first = await client.list(args, True)
    assert first["next_offset"] == 1 and first["has_more"] is True
    assert first["items"][0]["subject"] == "Hi"
    assert len(calls[0]["Body"]["ItemShape"]["AdditionalProperties"]) == 2
    assert (await client.list({**args, "offset": 2}))["has_more"] is False


def test_search_combines_false_filters_and_timezone_dates():
    built = restriction({"is_read": False, "has_attachments": False, "since": "2026-10-14T10:00:00+08:00", "subject": "test"})
    assert len(built["Item"]["Items"]) == 4
    assert built["Item"]["Items"][1]["FieldURIOrConstant"]["Item"]["Value"] == "2026-10-14T02:00:00.000Z"


@pytest.mark.asyncio
async def test_partial_failures_stay_visible_and_redacted():
    client, _calls = _fake([_response(_ok(), {"ResponseCode": "ErrorAccessDenied", "MessageText": "private secret"})])
    with pytest.raises(MailError, match="partially") as raised:
        await client.remove({"item_ids": ["1", "2"]})
    assert "private secret" not in str(raised.value)


@pytest.mark.asyncio
async def test_send_and_draft_keep_newlines_and_attachment_bytes():
    client, calls = _fake([_response(_ok()), _response(_ok(Items=[{"ItemId": {"Id": "draft"}}]))])
    args = {"to": ["a@example.com"], "cc": [], "bcc": [], "subject": "Hi", "body": "one\ntwo", "body_type": "Text", "attachments": [{"name": "a.txt", "content_type": "text/plain", "content_base64": "aGk="}]}
    await client.send(args)
    await client.send(args, True)
    assert calls[0]["Body"]["Items"][0]["Body"]["Value"] == "one\ntwo"
    assert calls[0]["Body"]["MessageDisposition"] == "SendAndSaveCopy"
    assert calls[1]["Body"]["MessageDisposition"] == "SaveOnly"
    assert calls[1]["Body"]["SavedItemFolderId"]["Id"] == "drafts"


@pytest.mark.asyncio
async def test_reply_and_updates_fetch_changekey_before_writing():
    item = {"ItemId": {"Id": "1", "ChangeKey": "latest"}}
    client, calls = _fake([_response(_ok(Items=[item])), _response(_ok()), _response(_ok(Items=[item])), _response(_ok())])
    await client.reference({"item_id": "1", "body": "hi", "reply_all": True})
    await client.update({"item_ids": ["1"]}, "IsRead", True)
    assert calls[1]["Body"]["Items"][0]["ReferenceItemId"]["ChangeKey"] == "latest"
    assert calls[1]["Body"]["Items"][0]["__type"] == "ReplyAllToItem:#Exchange"
    assert calls[3]["Body"]["ItemChanges"][0]["ItemId"]["ChangeKey"] == "latest"


@pytest.mark.asyncio
async def test_deleted_folder_move_uses_recoverable_delete():
    client, calls = _fake([_response(_ok())])
    await client.move({"item_ids": ["1"], "to_folder": "deleted"})
    assert calls[0]["Body"]["DeleteType"] == "MoveToDeletedItems"


@pytest.mark.asyncio
async def test_session_expiry_revokes_once_and_does_not_replay():
    calls = {"n": 0, "revoked": 0}

    class Session:
        def canary(self):
            return "test"

        async def request(self, url, **kwargs):
            calls["n"] += 1
            class Response:
                status = 440
                text = ""
            return Response()

        async def invalidate(self):
            calls["revoked"] += 1

    with pytest.raises(MailError, match="OWA_SESSION_EXPIRED"):
        await MailClient(Session()).call("CreateItem", {})
    assert calls == {"n": 1, "revoked": 1}
