import json
import re
from html.parser import HTMLParser
from urllib.parse import urljoin

from errors import MailError

_CONFIG = re.compile(r"\$Config\s*=\s*(\{.*?\});", re.DOTALL)
_HOSTS = {"mail.xjtlu.edu.cn", "uim.xjtlu.edu.cn", "login.microsoftonline.com", "login.windows.net"}


def trusted_url(value, base=None):
    from urllib.parse import urlsplit
    url = urljoin(base or "", value)
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in _HOSTS or parts.port or parts.username or parts.password:
        raise MailError("SSO returned an untrusted destination; login stopped.")
    return url


class _FormParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.form = None
        self._open = False

    def handle_starttag(self, tag, attrs):
        self._capture(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        self._capture(tag, attrs)

    def _capture(self, tag, attrs):
        tag = tag.lower()
        values = {key.lower(): value or "" for key, value in attrs}
        if tag == "form" and self.form is None:
            self.form = {"action": values.get("action", ""), "data": {}}
            self._open = True
            return
        if self._open and tag == "input" and values.get("name"):
            self.form["data"][values["name"]] = values.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self._open = False


def form_from(html, current):
    parser = _FormParser()
    parser.feed(html)
    parser.close()
    if parser.form is not None:
        return {"action": trusted_url(parser.form["action"] or current, current), "data": parser.form["data"]}
    match = _CONFIG.search(html)
    if not match:
        return None
    try:
        config = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    if not config.get("urlPost"):
        return None
    data = dict(config.get("oPostParams") or {})
    data["LoginOptions"] = "3"
    if config.get("sFTName") and config.get("sFT"):
        data[config["sFTName"]] = config["sFT"]
    if config.get("sCtx"):
        data["ctx"] = config["sCtx"]
    if config.get("canary"):
        data[config.get("sCanaryTokenName") or "canary"] = config["canary"]
    if config.get("sessionId"):
        data["hpgrequestid"] = config["sessionId"]
    return {"action": trusted_url(config["urlPost"], current), "data": data}
