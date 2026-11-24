import json
import re
import sys

_SECRET_KEY = re.compile(r"(authorization|cookie|password|otp|token|canary|secret|session|credential|content_base64)", re.I)
_SECRET_TEXT = re.compile(
    r"(?i)(bearer\s+)[^\s,;]+|(otpauth://)\S+|((?:password|secret|token|canary)=)[^&\s]+"
)
_sink = None


def set_log_sink(sink):
    global _sink
    _sink = sink


def redact(value):
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if _SECRET_KEY.search(str(key)):
                cleaned[key] = "[redacted]"
            else:
                cleaned[key] = redact(item)
        return cleaned
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return _SECRET_TEXT.sub(lambda match: (match.group(1) or match.group(2) or match.group(3)) + "[redacted]", value)
    return value


def public_text(value):
    return redact(value) if isinstance(value, str) else value


def emit(level, event, **fields):
    payload = {"level": level, "event": event, "service": "xjtlu-mail-mcp", **redact(fields)}
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if _sink is not None:
        _sink(line)
        return
    try:
        from js import console
        if level == "error":
            console.error(line)
        else:
            console.log(line)
    except ImportError:
        print(line, file=sys.stderr if level == "error" else sys.stdout)
