from http_util import HttpRequest
from protocol import MAX_BODY, handle_request

try:
    from workers import Response, WorkerEntrypoint
except ImportError:  # CPython unit tests import the module without Pyodide.
    Response = None

    class WorkerEntrypoint:  # type: ignore[no-redef]
        pass


_ENV_KEYS = (
    "MCP_AUTH_TOKEN",
    "MCP_ALLOWED_ORIGIN",
    "XJTLU_USERNAME",
    "XJTLU_PASSWORD",
    "XJTLU_OTP_URL",
    "XJTLU_EMAIL",
    "SESSION_CACHE_KEY",
    "CF_ACCOUNT_ID",
    "CF_KV_NAMESPACE_ID",
    "CF_KV_API_TOKEN",
)


def _present(value):
    return value is not None and type(value).__name__ not in {"JsNull", "JsUndefined"}


def python_env(js_env):
    env = {}
    for key in _ENV_KEYS:
        try:
            value = getattr(js_env, key)
        except Exception:
            continue
        if _present(value):
            env[key] = value if isinstance(value, str) else str(value)
    try:
        binding = getattr(js_env, "XJTLU_SESSION_KV")
    except Exception:
        binding = None
    if _present(binding) and not isinstance(binding, str):
        env["XJTLU_SESSION_KV"] = binding
    return env


async def python_request(request):
    method = request.method.value if hasattr(request.method, "value") else str(request.method)
    headers = {}
    for key, value in request.headers.items():
        headers[str(key).lower()] = str(value)
    body = b""
    if method not in {"GET", "HEAD", "OPTIONS", "DELETE"}:
        declared = headers.get("content-length")
        try:
            too_big = declared is not None and int(declared) > MAX_BODY
        except ValueError:
            too_big = False
        body = b"" if too_big else await request.bytes()
    return HttpRequest(method, str(request.url), headers, body)


def worker_response(result):
    if Response is None:
        raise RuntimeError("workers.Response is only available inside Python Workers.")
    body = None if result.status in {204, 205} or result.body == b"" else result.body
    return Response(body, status=result.status, headers=result.headers)


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        incoming = await python_request(request)
        result = await handle_request(incoming, python_env(self.env))
        return worker_response(result)
