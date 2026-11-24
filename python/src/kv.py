import json
import math
import re
import time

from errors import MailError
from http_util import UpstreamResponse

_HEX32 = re.compile(r"^[a-f0-9]{32}$", re.I)


class RestKV:
    def __init__(self, request):
        self._request = request

    async def get(self, key):
        return await self._request(key)

    async def put(self, key, value, expires):
        await self._request(key, value, expires)


def cloudflare_kv(env, fetcher=None, now=None):
    account = env.get("CF_ACCOUNT_ID")
    namespace = env.get("CF_KV_NAMESPACE_ID")
    token = env.get("CF_KV_API_TOKEN")
    if not account and not namespace and not token:
        return None
    if not (isinstance(account, str) and _HEX32.fullmatch(account) and isinstance(namespace, str) and _HEX32.fullmatch(namespace) and token):
        raise MailError("Configure CF_ACCOUNT_ID, CF_KV_NAMESPACE_ID and CF_KV_API_TOKEN.")
    base = f"https://api.cloudflare.com/client/v4/accounts/{account}/storage/kv/namespaces/{namespace}/values/"
    clock = now or (lambda: int(time.time() * 1000))

    async def request(key, value=None, expires=None):
        from urllib.parse import quote
        url = base + quote(key, safe="")
        if value is not None:
            ttl = max(60, math.ceil((expires - clock()) / 1000))
            url = f"{url}?expiration_ttl={ttl}"
        try:
            response = await fetcher(url, {
                "method": "GET" if value is None else "PUT",
                "redirect": "error",
                "timeout_ms": 5000,
                "headers": {"Authorization": f"Bearer {token}", **({} if value is None else {"Content-Type": "application/octet-stream"})},
                "body": value,
            })
            if not isinstance(response, UpstreamResponse):
                body = getattr(response, "body", b"")
                if hasattr(response, "text") and not isinstance(body, (bytes, bytearray)):
                    body = response.text.encode()
                response = UpstreamResponse(response.status, getattr(response, "headers", {}), body or b"")
            if len(response.body) > 256000:
                raise MailError("Cloudflare KV request failed or timed out (5s).")
            text = response.text
            if value is None and response.status == 404:
                try:
                    error = json.loads(text)
                except json.JSONDecodeError:
                    error = None
                if any(item.get("code") == 10009 for item in (error or {}).get("errors") or []):
                    return None
            if response.status < 200 or response.status >= 300:
                raise MailError("Cloudflare KV request failed or timed out (5s).")
            if value is not None and json.loads(text).get("success") is not True:
                raise MailError("Cloudflare KV request failed or timed out (5s).")
            return text
        except MailError:
            raise
        except Exception as error:
            raise MailError("Cloudflare KV request failed or timed out (5s).") from error

    return RestKV(request)


class BindingKV:
    """Workers KV binding adapted to put(key, value, expires_ms)."""

    def __init__(self, binding, now=None):
        self.binding = binding
        self.now = now or (lambda: int(time.time() * 1000))

    async def get(self, key):
        value = await self.binding.get(key)
        if value is None or type(value).__name__ in {"JsNull", "JsUndefined"}:
            return None
        return value if isinstance(value, str) else str(value)

    async def put(self, key, value, expires):
        ttl = max(60, math.ceil((expires - self.now()) / 1000))
        options = {"expirationTtl": ttl}
        try:
            from js import Object
            from pyodide.ffi import to_js
            options = to_js(options, dict_converter=Object.fromEntries)
        except ImportError:
            pass
        await self.binding.put(key, value, options)
