import json
from datetime import datetime, timezone

from auth import HOME
from errors import MailError
from http_util import dumps

_FIELDS = ["Subject", "DateTimeReceived", "From", "IsRead", "HasAttachments", "Importance", "Preview", "Size", "ConversationId"]
_FOLDERS = {
    "inbox": "inbox", "sent": "sentitems", "sentitems": "sentitems", "drafts": "drafts",
    "deleted": "deleteditems", "deleteditems": "deleteditems", "junk": "junkemail",
    "junkemail": "junkemail", "archive": "archive", "root": "msgfolderroot",
}


def ex(name):
    return f"{name}:#Exchange"


def prop(field):
    return {"__type": ex("PropertyUri"), "FieldURI": field}


def folder_id(folder):
    if folder in _FOLDERS:
        return {"__type": ex("DistinguishedFolderId"), "Id": _FOLDERS[folder]}
    return {"__type": ex("FolderId"), "Id": folder}


def _constant(value):
    return {"__type": ex("Constant"), "Value": value}


def restriction(args):
    parts = []
    for key, field in (("sender", "From"), ("recipient", "DisplayTo"), ("subject", "Subject"), ("body", "Body")):
        if args.get(key):
            parts.append({"__type": ex("Contains"), "ContainmentMode": "Substring", "ContainmentComparison": "IgnoreCase", "Item": prop(field), "Constant": {"Value": args[key]}})
    for key, field, operator in (
        ("since", "DateTimeReceived", "IsGreaterThanOrEqualTo"),
        ("until", "DateTimeReceived", "IsLessThan"),
        ("is_read", "IsRead", "IsEqualTo"),
        ("has_attachments", "HasAttachments", "IsEqualTo"),
        ("importance", "Importance", "IsEqualTo"),
    ):
        if key in args and args[key] is not None:
            value = _iso(args[key]) if key in {"since", "until"} else str(args[key]).lower() if isinstance(args[key], bool) else str(args[key])
            parts.append({"__type": ex(operator), "Item": prop(field), "FieldURIOrConstant": {"Item": _constant(value)}})
    if not parts:
        return None
    if len(parts) == 1:
        return {"Item": parts[0]}
    return {"Item": {"__type": ex("And"), "Items": parts}}


def _iso(value):
    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise MailError("Invalid timestamp.")
    moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _present(item, *path):
    current = item
    for key in path:
        if not isinstance(current, dict) or key not in current or current[key] is None:
            return None, False
        current = current[key]
    return current, True


def summary(item):
    sender = item.get("From") or {}
    if isinstance(sender, dict) and isinstance(sender.get("Mailbox"), dict):
        sender = sender["Mailbox"]
    result = {"subject": item.get("Subject") or "(无主题)", "sender": (sender.get("Name") if isinstance(sender, dict) else "") or "", "sender_email": (sender.get("EmailAddress") if isinstance(sender, dict) else "") or ""}
    item_id, ok = _present(item, "ItemId", "Id")
    if ok:
        result = {"item_id": item_id, **result}
    change_key, ok = _present(item, "ItemId", "ChangeKey")
    if ok:
        result["change_key"] = change_key
    for source, target in (
        ("DateTimeReceived", "received"), ("IsRead", "is_read"), ("HasAttachments", "has_attachments"),
        ("Importance", "importance"), ("Size", "size"),
    ):
        if source in item and item[source] is not None:
            result[target] = item[source]
    result["preview"] = item.get("Preview") or ""
    conversation, ok = _present(item, "ConversationId", "Id")
    if ok:
        result["conversation_id"] = conversation
    return result


def _number(value):
    if isinstance(value, bool) or value is None:
        return float("nan")
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def page(root, offset, count):
    last = root.get("IncludesLastItemInRange") is True or root.get("IncludesLastItemInRange") == "true"
    nxt = _number(root.get("IndexedPagingOffset"))
    total_raw = _number(root.get("TotalItemsInView"))
    total = total_raw if total_raw == total_raw else None
    has_more = not last and count > 0 and (total is None or offset + count < total)
    if last or not count or (total is not None and offset + count >= total):
        next_offset = None
    else:
        next_offset = nxt if nxt > offset else offset + count
    return {"total": total, "has_more": has_more, "next_offset": next_offset}


def _address(email):
    return {"__type": ex("EmailAddress"), "RoutingType": "SMTP", "EmailAddress": email, "Name": email}


def _content(args):
    return {"__type": ex("BodyContentType"), "BodyType": args.get("body_type") or "Text", "Value": args.get("body") or ""}


def _omit(value):
    if isinstance(value, dict):
        return {key: _omit(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_omit(item) for item in value]
    return value


class MailClient:
    def __init__(self, session):
        self.session = session

    async def call(self, action, body):
        payload = {
            "__type": ex(f"{action}JsonRequest"),
            "Header": {
                "__type": ex("JsonRequestHeaders"),
                "RequestServerVersion": "Exchange2013",
                "TimeZoneContext": {
                    "__type": ex("TimeZoneContext"),
                    "TimeZoneDefinition": {"__type": ex("TimeZoneDefinitionType"), "Id": "China Standard Time"},
                },
            },
            "Body": {"__type": ex(f"{action}Request"), **body},
        }
        response = await self.session.request(f"{HOME}service.svc?action={action}&app=Mail", method="POST", follow=False, headers={
            "Content-Type": "application/json; charset=utf-8",
            "Action": action,
            "X-Requested-With": "XMLHttpRequest",
            "X-OWA-CANARY": self.session.canary(),
        }, body=dumps(_omit(payload)))
        if response.status in {301, 302, 401, 403, 440}:
            invalidate = getattr(self.session, "invalidate", None)
            if invalidate:
                await invalidate()
            raise MailError("OWA_SESSION_EXPIRED")
        persist = getattr(self.session, "persist", None)
        if persist:
            await persist()
        if response.status != 200:
            raise MailError(f"OWA {action}: HTTP {response.status}; write outcome may be unknown. Do not blindly retry writes.", write_uncertain=True)
        try:
            data = json.loads(response.text)
        except json.JSONDecodeError as error:
            raise MailError("OWA returned a non-JSON response.", write_uncertain=True) from error
        messages = ((data.get("Body") or {}).get("ResponseMessages") or {}).get("Items")
        if not isinstance(messages, list) or not messages:
            raise MailError(f"OWA {action}: malformed response.")
        failures = []
        for index, message in enumerate(messages):
            code = message.get("ResponseCode")
            if code != "NoError":
                failures.append({"index": index, "code": code if isinstance(code, str) and re_error(code) else "UnknownError"})
        if failures:
            raise MailError(f"OWA {action}: {json.dumps(failures, separators=(',', ':'))}. Batch may be partially applied.", write_uncertain=True)
        return messages

    async def list(self, args, titles=False):
        response = (await self.call("FindItem", {
            "ItemShape": {"__type": ex("ItemResponseShape"), "BaseShape": "IdOnly", "AdditionalProperties": [prop(field) for field in (["Subject", "DateTimeReceived"] if titles else _FIELDS)]},
            "ParentFolderIds": [folder_id(args["folder"])],
            "Traversal": "Shallow",
            "Paging": {"__type": ex("IndexedPageView"), "BasePoint": "Beginning", "Offset": args["offset"], "MaxEntriesReturned": args["limit"]},
            "ViewFilter": "All",
            "ClutterFilter": "All",
            "SortOrder": [{"__type": ex("SortResults"), "Order": "Ascending" if args.get("ascending") else "Descending", "Path": prop("DateTimeReceived")}],
            "Restriction": restriction(args),
        }))[0]
        root = response.get("RootFolder")
        if not root:
            raise MailError("OWA FindItem: missing RootFolder.")
        items = root.get("Items") or []
        if titles:
            rendered = []
            for item in items:
                entry = {"subject": item.get("Subject") or "(无主题)"}
                item_id, ok = _present(item, "ItemId", "Id")
                if ok:
                    entry = {"item_id": item_id, **entry}
                if item.get("DateTimeReceived") is not None:
                    entry["received"] = item["DateTimeReceived"]
                rendered.append(entry)
        else:
            rendered = [summary(item) for item in items]
        return {"folder": args["folder"], **page(root, args["offset"], len(items)), "items": rendered}

    async def get(self, item_id, body_type="Text"):
        response = (await self.call("GetItem", {
            "ItemShape": {
                "__type": ex("ItemResponseShape"), "BaseShape": "AllProperties", "BodyType": body_type,
                "FilterHtmlContent": True, "AddBlankTargetToLinks": True, "MaximumBodySize": 1048576,
                "AdditionalProperties": [prop("Attachments")],
            },
            "ItemIds": [{"__type": ex("ItemId"), "Id": item_id}],
        }))[0]
        items = response.get("Items") or []
        if not items:
            raise MailError("OWA GetItem: missing message.")
        return items[0]

    async def read(self, args):
        item = await self.get(args["item_id"], args.get("body_type") or "Text")
        body = item.get("Body") or item.get("NormalizedBody") or {}
        attachments = []
        for attachment in item.get("Attachments") or []:
            entry = {}
            attachment_id, ok = _present(attachment, "AttachmentId", "Id")
            if ok:
                entry["attachment_id"] = attachment_id
            entry.update({
                "name": attachment.get("Name"),
                "content_type": attachment.get("ContentType"),
                "size": attachment.get("Size"),
                "is_inline": attachment.get("IsInline"),
            })
            attachments.append({key: value for key, value in entry.items() if value is not None})
        return {
            **summary(item),
            "body": body.get("Value") or "",
            "body_type": body.get("BodyType") or args.get("body_type"),
            "body_truncated": body.get("IsTruncated") is True,
            "to": item.get("ToRecipients") or [],
            "cc": item.get("CcRecipients") or [],
            "attachments": attachments,
        }

    async def list_folders(self, args):
        response = (await self.call("FindFolder", {
            "Traversal": "Deep",
            "FolderShape": {"__type": ex("FolderResponseShape"), "BaseShape": "Default", "AdditionalProperties": [prop(field) for field in ("DisplayName", "TotalCount", "UnreadCount", "ChildFolderCount")]},
            "ParentFolderIds": [folder_id("root")],
            "Paging": {"__type": ex("IndexedPageView"), "BasePoint": "Beginning", "Offset": args["offset"], "MaxEntriesReturned": args["limit"]},
        }))[0]
        if not response.get("RootFolder"):
            raise MailError("OWA FindFolder: missing RootFolder.")
        items = response["RootFolder"].get("Folders") or []
        return {**page(response["RootFolder"], args["offset"], len(items)), "folders": items}

    async def stats(self, args):
        response = (await self.call("GetFolder", {
            "FolderShape": {"__type": ex("FolderResponseShape"), "BaseShape": "Default", "AdditionalProperties": [prop(field) for field in ("TotalCount", "UnreadCount", "ChildFolderCount")]},
            "FolderIds": [folder_id(args["folder"])],
        }))[0]
        if not response.get("Folders"):
            raise MailError("OWA GetFolder: missing folder.")
        return {"folders": response["Folders"]}

    async def attachment(self, args):
        response = (await self.call("GetAttachment", {"AttachmentIds": [{"__type": ex("AttachmentId"), "Id": args["attachment_id"]}]}))[0]
        attachment = (response.get("Attachments") or [None])[0]
        if not isinstance(attachment, dict) or not isinstance(attachment.get("Content"), str):
            raise MailError("No file content returned for attachment.")
        if len(attachment["Content"]) > 2800000:
            raise MailError("Attachment exceeds 2 MiB MCP download limit; use OWA for this attachment.")
        return {"name": attachment.get("Name"), "content_type": attachment.get("ContentType"), "content_base64": attachment["Content"]}

    async def send(self, args, draft=False):
        item = {
            "__type": ex("Message"),
            "Subject": args["subject"],
            "Body": _content(args),
            "ToRecipients": [_address(email) for email in args["to"]],
            "CcRecipients": [_address(email) for email in args.get("cc") or []],
            "BccRecipients": [_address(email) for email in args.get("bcc") or []],
            "Attachments": [{"__type": ex("FileAttachment"), "Name": attachment["name"], "ContentType": attachment.get("content_type") or "application/octet-stream", "Content": attachment["content_base64"]} for attachment in args.get("attachments") or []],
        }
        body = {"Items": [item], "MessageDisposition": "SaveOnly" if draft else "SendAndSaveCopy"}
        if draft:
            body["SavedItemFolderId"] = folder_id("drafts")
        return {"responses": await self.call("CreateItem", body)}

    async def reference(self, args, forward=False):
        original = await self.get(args["item_id"])
        item_id = original.get("ItemId") or {}
        if not item_id.get("ChangeKey"):
            raise MailError("Missing ChangeKey; write stopped.")
        kind = "ForwardItem" if forward else "ReplyAllToItem" if args.get("reply_all") else "ReplyToItem"
        item = {"__type": ex(kind), "ReferenceItemId": {"__type": ex("ItemId"), **item_id}, "NewBodyContent": _content(args)}
        if forward:
            item["ToRecipients"] = [_address(email) for email in args["to"]]
        return {"responses": await self.call("CreateItem", {"Items": [item], "MessageDisposition": "SendAndSaveCopy"})}

    async def update(self, args, field, value):
        ids = []
        for item_id in args["item_ids"]:
            item = await self.get(item_id)
            identity = item.get("ItemId") or {}
            if not identity.get("ChangeKey"):
                raise MailError("Missing ChangeKey; write stopped.")
            ids.append({"__type": ex("ItemId"), **identity})
        return {"responses": await self.call("UpdateItem", {
            "ConflictResolution": "AutoResolve",
            "MessageDisposition": "SaveOnly",
            "ItemChanges": [{
                "__type": ex("ItemChange"),
                "ItemId": identity,
                "Updates": [{"__type": ex("SetItemField"), "Path": prop(field), "Item": {"__type": ex("Message"), field: value}}],
            } for identity in ids],
        })}

    async def remove(self, args):
        return {"responses": await self.call("DeleteItem", {"DeleteType": "MoveToDeletedItems", "ItemIds": [{"__type": ex("ItemId"), "Id": item_id} for item_id in args["item_ids"]]})}

    async def move(self, args):
        if args["to_folder"] in {"deleted", "deleteditems"}:
            return await self.remove(args)
        return {"responses": await self.call("MoveItem", {"ToFolderId": folder_id(args["to_folder"]), "ItemIds": [{"__type": ex("ItemId"), "Id": item_id} for item_id in args["item_ids"]]})}


def re_error(code):
    import re
    return re.fullmatch(r"Error[A-Za-z0-9]+", code) is not None


MailClient.listFolders = MailClient.list_folders
