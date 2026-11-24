import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

_SPLIT = re.compile(r",(?=\s*[^;,=\s]+\s*=)")
_REGISTRABLE = ("xjtlu.edu.cn", "microsoftonline.com", "windows.net")


def split_cookies(header):
    if not header:
        return []
    return [part for part in _SPLIT.split(header) if part]


def _iso_ms(moment):
    moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _default_path(path):
    if not path or not path.startswith("/"):
        return "/"
    slash = path.rfind("/")
    return path[:slash] or "/"


def _domain_matches(host, domain, host_only):
    host = host.lower()
    domain = domain.lower()
    if host_only:
        return host == domain
    return host == domain or host.endswith("." + domain)


def _path_matches(request_path, cookie_path):
    if request_path == cookie_path:
        return True
    prefix = cookie_path if cookie_path.endswith("/") else cookie_path + "/"
    return request_path.startswith(prefix)


def _allowed_domain(host, domain):
    host = host.lower().rstrip(".")
    domain = domain.lower().rstrip(".")
    if not _domain_matches(host, domain, False):
        return False
    if domain == host:
        return True
    return any(domain == base or domain.endswith("." + base) for base in _REGISTRABLE)


class CookieJar:
    def __init__(self):
        self.cookies = []

    def set_cookie(self, header, url):
        parts = urlsplit(url)
        host = parts.hostname or ""
        parsed = _parse_cookie(header, host, parts.path or "/")
        if parsed is None:
            return
        self.cookies = [cookie for cookie in self.cookies if not _same_slot(cookie, parsed)]
        if not parsed.get("deleted"):
            self.cookies.append(parsed)

    def get_cookie_string(self, url):
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        path = parts.path or "/"
        secure_url = parts.scheme == "https"
        matched = []
        for cookie in self.cookies:
            if cookie.get("secure") and not secure_url:
                continue
            if cookie.get("expires") is not None and cookie["expires"] <= datetime.now(timezone.utc):
                continue
            if not _domain_matches(host, cookie["domain"], cookie["hostOnly"]):
                continue
            if not _path_matches(path, cookie["path"]):
                continue
            matched.append(cookie)
        matched.sort(key=lambda cookie: (-len(cookie["path"]), cookie["creation"]))
        return "; ".join(f"{cookie['key']}={cookie['value']}" for cookie in matched)

    def canary(self, url="https://mail.xjtlu.edu.cn/owa/"):
        prefix = "X-OWA-CANARY="
        for part in self.get_cookie_string(url).split("; "):
            if part.startswith(prefix):
                return part[len(prefix):]
        return None

    def serialize(self):
        return {
            "version": "tough-cookie@6.0.2",
            "storeType": "MemoryCookieStore",
            "rejectPublicSuffixes": True,
            "enableLooseMode": False,
            "allowSpecialUseDomain": True,
            "prefixSecurity": "silent",
            "cookies": [_public_cookie(cookie) for cookie in self.cookies],
        }

    @classmethod
    def deserialize(cls, payload):
        jar = cls()
        for raw in payload.get("cookies") or []:
            cookie = {
                "key": raw["key"],
                "value": raw.get("value") or "",
                "domain": (raw.get("domain") or "").lower(),
                "path": raw.get("path") or "/",
                "secure": bool(raw.get("secure")),
                "httpOnly": bool(raw.get("httpOnly")),
                "hostOnly": bool(raw.get("hostOnly", True)),
                "creation": raw.get("creation") or _iso_ms(datetime.now(timezone.utc)),
                "sameSite": raw.get("sameSite"),
                "expires": _parse_iso(raw.get("expires")),
            }
            jar.cookies.append(cookie)
        return jar


def _parse_iso(value):
    if not value or value == "Infinity":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _same_slot(left, right):
    return left["key"].lower() == right["key"].lower() and left["domain"] == right["domain"] and left["path"] == right["path"]


def _public_cookie(cookie):
    exported = {
        "key": cookie["key"],
        "value": cookie["value"],
        "domain": cookie["domain"],
        "path": cookie["path"],
    }
    if cookie.get("expires") is not None:
        exported["expires"] = _iso_ms(cookie["expires"])
    if cookie.get("secure"):
        exported["secure"] = True
    if cookie.get("httpOnly"):
        exported["httpOnly"] = True
    exported["hostOnly"] = bool(cookie.get("hostOnly"))
    exported["creation"] = cookie["creation"]
    if cookie.get("sameSite"):
        exported["sameSite"] = cookie["sameSite"]
    return exported


def _parse_cookie(header, host, request_path):
    pieces = [part.strip() for part in header.split(";") if part.strip()]
    if not pieces or "=" not in pieces[0]:
        return None
    name, value = pieces[0].split("=", 1)
    name = name.strip()
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
    secure = False
    http_only = False
    domain = None
    path = None
    expires = None
    max_age = None
    same_site = None
    for attribute in pieces[1:]:
        if "=" in attribute:
            key, raw = attribute.split("=", 1)
            raw = raw.strip()
        else:
            key, raw = attribute, ""
        key = key.strip().lower()
        if key == "secure":
            secure = True
        elif key == "httponly":
            http_only = True
        elif key == "domain" and raw:
            domain = raw.lstrip(".").lower()
        elif key == "path" and raw:
            path = raw if raw.startswith("/") else _default_path(request_path)
        elif key == "max-age":
            try:
                max_age = int(raw)
            except ValueError:
                max_age = None
        elif key == "expires" and raw:
            try:
                expires = parsedate_to_datetime(raw)
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError, IndexError):
                expires = None
        elif key == "samesite" and raw:
            same_site = raw.lower()
    host_only = domain is None
    if host_only:
        domain = host.lower()
    elif not _allowed_domain(host, domain):
        return None
    if path is None:
        path = _default_path(request_path)
    if max_age is not None:
        if max_age <= 0:
            return {"key": name, "domain": domain, "path": path, "deleted": True}
        expires = datetime.now(timezone.utc).replace(microsecond=0) + _seconds(max_age)
    deleted = expires is not None and expires <= datetime.now(timezone.utc)
    return {
        "key": name,
        "value": value,
        "domain": domain,
        "path": path,
        "secure": secure,
        "httpOnly": http_only,
        "hostOnly": host_only,
        "creation": _iso_ms(datetime.now(timezone.utc)),
        "sameSite": same_site,
        "expires": expires,
        "deleted": deleted,
    }


def _seconds(amount):
    from datetime import timedelta
    return timedelta(seconds=amount)
