from urllib.parse import parse_qs, urlsplit

import pytest

from errors import MailError
from http_util import UpstreamResponse
from kv import cloudflare_kv


ENV = {"CF_ACCOUNT_ID": "a" * 32, "CF_KV_NAMESPACE_ID": "b" * 32, "CF_KV_API_TOKEN": "test-token"}


@pytest.mark.asyncio
async def test_cloudflare_rest_get_and_put_are_scoped():
    calls = []

    async def fetcher(url, options):
        calls.append({"url": url, **options})
        body = b"encrypted" if options["method"] == "GET" else b'{"success":true}'
        return UpstreamResponse(200, {}, body)

    kv = cloudflare_kv(ENV, fetcher, lambda: 1_000)
    assert await kv.get("a/b") == "encrypted"
    await kv.put("key", "ciphertext", 1_000 + 3_600_000)
    assert calls[0]["url"].endswith("/a%2Fb")
    assert calls[0]["headers"]["Authorization"] == "Bearer test-token"
    assert calls[0]["redirect"] == "error"
    assert calls[1]["body"] == "ciphertext"
    assert int(parse_qs(urlsplit(calls[1]["url"]).query)["expiration_ttl"][0]) <= 3600


@pytest.mark.asyncio
async def test_only_missing_keys_are_misses():
    async def missing(url, options):
        return UpstreamResponse(404, {}, b'{"errors":[{"code":10009}]}')

    assert await cloudflare_kv(ENV, missing).get("missing") is None
    for status in (401, 403, 404, 429, 500):
        async def failed(url, options, status=status):
            return UpstreamResponse(status, {}, b"{}")

        with pytest.raises(MailError, match="Cloudflare KV request failed"):
            await cloudflare_kv(ENV, failed).get("key")

    async def exploded(url, options):
        raise RuntimeError("secret")

    with pytest.raises(MailError, match="Cloudflare KV request failed"):
        await cloudflare_kv(ENV, exploded).get("key")
    assert cloudflare_kv({}) is None
    with pytest.raises(MailError, match="Configure"):
        cloudflare_kv({"CF_KV_API_TOKEN": "test"}, fetcher=exploded)
