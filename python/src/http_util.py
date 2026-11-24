import json
from urllib.parse import urlsplit

from errors import MailError


class HttpRequest:
    def __init__(self, method, url, headers, body=b""):
        self.method = method.upper()
        self.url = url
        self.headers = {str(key).lower(): value for key, value in (headers or {}).items()}
        self.body = body if isinstance(body, bytes) else (body or "").encode()


class HttpResponse:
    def __init__(self, status, body=b"", headers=None):
        self.status = status
        self.body = b"" if body is None else body if isinstance(body, bytes) else str(body).encode()
        self.headers = {str(key): str(value) for key, value in (headers or {}).items()}

    def text(self):
        return self.body.decode()

    def json(self):
        return json.loads(self.body or b"null")

    def header(self, name):
        folded = name.lower()
        for key, value in self.headers.items():
            if key.lower() == folded:
                return value
        return None


class UpstreamResponse:
    def __init__(self, status, headers=None, body=b"", set_cookies=None):
        self.status = status
        self.headers = {str(key).lower(): value for key, value in (headers or {}).items()}
        self.body = body if isinstance(body, bytes) else str(body).encode()
        self._set_cookies = set_cookies

    @property
    def text(self):
        return self.body.decode("utf-8", "replace")

    def header(self, name):
        return self.headers.get(name.lower())

    def set_cookies(self):
        if self._set_cookies is not None:
            return list(self._set_cookies)
        raw = self.header("set-cookie")
        if not raw:
            return []
        from cookies import split_cookies
        return split_cookies(raw)


def origin_of(url):
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}"


def coerce_chunk(value):
    if isinstance(value, str):
        return value.encode()
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, list) and all(isinstance(item, int) and 0 <= item <= 255 for item in value):
        return bytes(value)
    to_py = getattr(value, "to_py", None)
    if callable(to_py):
        return coerce_chunk(to_py())
    byte_length = getattr(value, "byteLength", None)
    if isinstance(byte_length, int) and byte_length >= 0 and hasattr(value, "__getitem__"):
        return bytes(int(value[index]) & 255 for index in range(byte_length))
    raise MailError("Upstream response chunk has an unsupported type.")


def collect_chunks(chunks, max_bytes):
    size = 0
    out = []
    for chunk in chunks:
        data = coerce_chunk(chunk)
        size += len(data)
        if size > max_bytes:
            raise MailError("Upstream response exceeds size limit.")
        out.append(data)
    return b"".join(out)


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
