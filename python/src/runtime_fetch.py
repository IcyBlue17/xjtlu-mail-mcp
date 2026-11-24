from http_util import UpstreamResponse, coerce_chunk
from errors import MailError


async def _read_body(response, max_bytes):
    js_response = response.js_object
    stream = js_response.body
    if stream is None:
        return b""
    reader = stream.getReader()
    chunks = []
    size = 0
    try:
        while True:
            piece = await reader.read()
            if piece.done:
                break
            data = coerce_chunk(piece.value)
            size += len(data)
            if size > max_bytes:
                raise MailError("Upstream response exceeds size limit.")
            chunks.append(data)
    finally:
        try:
            await reader.cancel()
        except Exception:
            pass
    return b"".join(chunks)


def _header_map(response):
    headers = {}
    try:
        for key, value in response.headers.items():
            headers[str(key)] = str(value)
    except Exception:
        pass
    return headers


def _set_cookies(response):
    try:
        raw = response.js_object.headers.getSetCookie()
    except Exception:
        raw = None
    if raw is None:
        combined = _header_map(response).get("set-cookie")
        return [combined] if combined else []
    if hasattr(raw, "to_py"):
        raw = raw.to_py()
    return [str(item) for item in list(raw)]


async def workers_fetcher(url, options):
    """Outbound HTTP via the Workers fetch API. Do not use urllib or httpx sockets."""
    from js import AbortSignal
    from workers import fetch
    method = options.get("method") or "GET"
    init = {
        "method": method,
        "headers": options.get("headers") or {},
        "redirect": options.get("redirect") or "manual",
    }
    if options.get("body") is not None:
        init["body"] = options["body"]
    timeout = int(options.get("timeout_ms") or 25000)
    try:
        init["signal"] = AbortSignal.timeout(timeout)
    except Exception:
        pass
    response = await fetch(url, **init)
    limit = 256000 if timeout <= 5000 else 8 * 1024 * 1024
    body = await _read_body(response, limit)
    return UpstreamResponse(int(response.status), _header_map(response), body, _set_cookies(response))
