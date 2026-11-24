import json
import re
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cookies import CookieJar, split_cookies
from crypto_backend import encrypt_password, hotp
from errors import MailError
from html_form import form_from, trusted_url
from http_util import UpstreamResponse, collect_chunks

HOME = "https://mail.xjtlu.edu.cn/owa/"
UIM = "https://uim.xjtlu.edu.cn"
IE_UA = "Mozilla/4.0 (compatible; MSIE 8.0; Windows NT 6.1; Trident/4.0)"
UIM_UA = "Mozilla/5.0 (darwin) AppleWebKit/537.36 (KHTML, like Gecko) jsdom/30.0.1"
_WAF = re.compile(r"\$_(?:ss|ts)\s*[=\.]")
_BASE32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def totp(uri, now=None):
    parts = urlsplit(uri)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    secret = (query.get("secret") or "").upper().rstrip("=")
    algorithm = (query.get("algorithm") or "SHA1").upper()
    digits = int(query.get("digits") or 6)
    period = int(query.get("period") or 30)
    if parts.scheme != "otpauth" or parts.hostname != "totp" or not re.fullmatch(r"[A-Z2-7]+", secret):
        raise MailError("Invalid XJTLU_OTP_URL.")
    if algorithm not in {"SHA1", "SHA256", "SHA512"} or digits not in {6, 8} or period < 1:
        raise MailError("Invalid XJTLU_OTP_URL.")
    bits = 0
    value = 0
    raw = bytearray()
    for char in secret:
        value = (value << 5) | _BASE32.index(char)
        bits += 5
        if bits >= 8:
            bits -= 8
            raw.append((value >> bits) & 255)
    moment = datetime.now(timezone.utc).timestamp() * 1000 if now is None else now() if callable(now) else now
    counter = int(moment / 1000 / period)
    return hotp(bytes(raw), counter, algorithm, digits)


class Session:
    def __init__(self, fetcher):
        self.jar = CookieJar()
        self.fetcher = fetcher

    def canary(self):
        return self.jar.canary(HOME)

    async def request(self, value, method="GET", body=None, headers=None, follow=True, ua=IE_UA, timeout_ms=25000):
        url = trusted_url(value)
        headers = dict(headers or {})
        for _ in range(15):
            outbound = {
                "User-Agent": ua,
                "Accept": "*/*",
                "Accept-Encoding": "identity",
                **headers,
                "Cookie": self.jar.get_cookie_string(url),
            }
            response = await self.fetcher(url, {
                "method": method,
                "body": body,
                "redirect": "manual",
                "timeout_ms": timeout_ms,
                "headers": outbound,
            })
            if not isinstance(response, UpstreamResponse):
                response = _normalize_response(response)
            for cookie in response.set_cookies():
                self.jar.set_cookie(cookie, url)
            location = response.header("location")
            if follow and location and response.status in {301, 302, 303, 307, 308}:
                url = trusted_url(location, url)
                if response.status == 303 or (response.status in {301, 302} and method == "POST"):
                    method = "GET"
                    body = None
                    headers = {}
                continue
            if len(response.body) > 8 * 1024 * 1024:
                raise MailError("Upstream response exceeds size limit.")
            text = response.text
            if response.status == 412 or _WAF.search(text[:1000]):
                raise MailError("UIM WAF challenge: darwin UA was not accepted by this network.")
            return _Result(response.status, response, text, url)
        raise MailError("Too many SSO redirects.")


class _Result:
    def __init__(self, status, response, text, url):
        self.status = status
        self.headers = response
        self.text = text
        self.url = url


def _normalize_response(response):
    status = getattr(response, "status", None)
    body = getattr(response, "body", None)
    if body is None and hasattr(response, "text"):
        body = response.text.encode()
    headers = getattr(response, "headers", {}) or {}
    set_cookies = response.set_cookies() if hasattr(response, "set_cookies") else None
    return UpstreamResponse(status, headers, body or b"", set_cookies)


def _json(result, stage):
    if result.status != 200:
        raise MailError(f"{stage}: HTTP {result.status}.")
    try:
        return json.loads(result.text)
    except json.JSONDecodeError as error:
        raise MailError(f"{stage}: expected JSON response.") from error


async def _post_form(session, form, ua):
    return await session.request(form["action"], method="POST", body=urlencode(form["data"]), headers={"Content-Type": "application/x-www-form-urlencoded"}, ua=ua)


def _code(value):
    return re.sub(r"[^A-Za-z0-9_-]", "", str(value))[:40]


async def login(env, fetcher, rng=None, now=None):
    for key in ("XJTLU_USERNAME", "XJTLU_PASSWORD", "XJTLU_OTP_URL"):
        if not env.get(key):
            raise MailError(f"Missing {key}.")
    random = rng or (lambda size: __import__("secrets").token_bytes(size))
    session = Session(fetcher)
    initial = await session.request(HOME, follow=False)
    location = initial.headers.header("location")
    if not location:
        raise MailError("OWA did not return the Microsoft SSO redirect.")
    microsoft = urlsplit(trusted_url(location, HOME))
    query = dict(parse_qsl(microsoft.query, keep_blank_values=True))
    query["login_hint"] = env.get("XJTLU_EMAIL") or f"{env['XJTLU_USERNAME']}@student.xjtlu.edu.cn"
    saml = await session.request(urlunsplit(microsoft._replace(query=urlencode(query))))
    idp = form_from(saml.text, saml.url)
    fields = ",".join(key for key in (idp or {}).get("data", {}) if re.fullmatch(r"[A-Za-z0-9_]{1,40}", key))
    code = re.search(r"AADSTS[0-9]+", saml.text)
    if not idp or "SAMLRequest" not in idp["data"] or urlsplit(idp["action"]).hostname != "uim.xjtlu.edu.cn":
        raise MailError(
            f"Missing school SAMLRequest form (HTTP {saml.status}; host {urlsplit(saml.url).hostname}; "
            f"bytes {len(saml.text)}; fields {fields}; {code.group(0) if code else 'no AADSTS code'})."
        )
    await session.request(f"{UIM}/", follow=False, ua=UIM_UA)
    policy = _json(await session.request(f"{UIM}/esc-sso/api/v3/auth/policy", ua=UIM_UA), "UIM policy")
    param = (policy.get("data") or {}).get("param") or {}
    public_key = param.get("publicKey")
    public_key_id = param.get("publicKeyId")
    if not public_key or not public_key_id:
        raise MailError("UIM policy is missing its public key.")

    async def authenticate(payload):
        return _json(await session.request(
            f"{UIM}/esc-sso/api/v3/auth/doLogin",
            method="POST",
            ua=UIM_UA,
            headers={"Content-Type": "application/json"},
            body=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        ), "UIM login")

    result = await authenticate({"authType": "webLocalAuth", "dataField": {
        "username": env["XJTLU_USERNAME"],
        "password": encrypt_password(env["XJTLU_PASSWORD"], public_key, random),
        "publicKeyId": public_key_id,
    }})
    password_code = _code(result.get("code"))
    redirect = str((result.get("data") or {}).get("redirect") if isinstance(result.get("data"), dict) else result.get("data") or "")
    if str(result.get("code")) != "0" or "mfaLogin" in redirect:
        result = await authenticate({"authType": "webOtpAuth", "dataField": {
            "username": env["XJTLU_USERNAME"],
            "password": "",
            "otp": totp(env["XJTLU_OTP_URL"], now),
        }, "redirectUri": ""})
    if str(result.get("code")) != "0":
        raise MailError(f"UIM rejected login (password code {password_code}; final code {_code(result.get('code'))}); check credentials and OTP.")
    response = await _post_form(session, idp, UIM_UA)
    assertion = form_from(response.text, response.url)
    if not assertion or "SAMLResponse" not in assertion["data"]:
        raise MailError("IdP did not return SAMLResponse.")
    response = await _post_form(session, assertion, IE_UA)
    for _ in range(12):
        if session.canary():
            break
        form = form_from(response.text, response.url)
        if not form:
            break
        response = await _post_form(session, form, IE_UA)
    if not session.canary():
        raise MailError("SSO did not return X-OWA-CANARY.")
    return session


def limited_body(chunks, max_bytes=8 * 1024 * 1024):
    return collect_chunks(chunks, max_bytes)
