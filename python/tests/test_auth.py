import json

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from auth import IE_UA, HOME, Session, UIM_UA, encrypt_password, login, totp
from errors import MailError
from html_form import form_from, trusted_url
from http_util import UpstreamResponse


def _pem_body():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
    body = "".join(line for line in pem.splitlines() if not line.startswith("-----"))
    return key, body


def test_rfc6238_totp_vector():
    assert totp("otpauth://totp?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&digits=8", 59000) == "94287082"
    with pytest.raises(MailError):
        totp("https://evil.test/?secret=ABC")


def test_rsa_pkcs1_is_randomized_and_keeps_unicode():
    key, body = _pem_body()
    first = encrypt_password("密码123", body, __import__("secrets").token_bytes)
    second = encrypt_password("密码123", body, __import__("secrets").token_bytes)
    assert first != second
    numbers = key.private_numbers()
    block = pow(int.from_bytes(__import__("base64").b64decode(first), "big"), numbers.d, numbers.public_numbers.n)
    size = (numbers.public_numbers.n.bit_length() + 7) // 8
    raw = block.to_bytes(size, "big")
    assert raw[0] == 0 and raw[1] == 2
    end = raw.index(0, 2)
    assert end >= 10
    assert raw[end + 1:] == "密码123".encode()


def test_sso_form_parsing_rejects_untrusted_destinations():
    parsed = form_from('<form action="/sso?a=1&amp;b=2"><input name="SAMLResponse" value="a&amp;b"></form>', "https://uim.xjtlu.edu.cn/")
    assert parsed["data"] == {"SAMLResponse": "a&b"}
    config = form_from('$Config={"urlPost":"/kmsi","sFTName":"flowToken","sFT":"token"};', "https://login.microsoftonline.com/")
    assert config["data"]["flowToken"] == "token"
    with pytest.raises(MailError):
        trusted_url("https://mail.xjtlu.edu.cn.evil.com/")
    with pytest.raises(MailError):
        form_from('<form action="http://uim.xjtlu.edu.cn/"></form>', "https://uim.xjtlu.edu.cn/")


@pytest.mark.asyncio
async def test_cookie_jar_keeps_host_boundaries():
    calls = []

    async def fetcher(url, options):
        calls.append(options["headers"]["Cookie"])
        if len(calls) == 1:
            return UpstreamResponse(302, {"location": "https://login.microsoftonline.com/"}, b"", ["secret=123; Path=/; Secure"])
        return UpstreamResponse(200, {}, b"ok")

    await Session(fetcher).request("https://mail.xjtlu.edu.cn/owa/")
    assert calls[1] == ""


@pytest.mark.asyncio
async def test_pure_http_login_follows_uim_otp_saml_and_kmsi():
    _key, pem = _pem_body()
    steps = {"n": 0}

    async def fetcher(url, options):
        steps["n"] += 1
        step = steps["n"]
        if 3 <= step <= 7:
            assert options["headers"]["User-Agent"] == UIM_UA
        if step == 1:
            return UpstreamResponse(302, {"location": "https://login.microsoftonline.com/auth"}, b"")
        if step == 2:
            return UpstreamResponse(200, {}, b'<form action="https://uim.xjtlu.edu.cn/idp"><input name="SAMLRequest" value="request"></form>')
        if step == 3:
            return UpstreamResponse(200, {}, b"uim")
        if step == 4:
            return UpstreamResponse(200, {}, json.dumps({"data": {"param": {"publicKey": pem, "publicKeyId": "1"}}}).encode())
        if step == 5:
            assert json.loads(options["body"])["authType"] == "webLocalAuth"
            return UpstreamResponse(200, {}, json.dumps({"code": 0, "data": {"redirect": "mfaLogin"}}).encode())
        if step == 6:
            assert __import__("re").fullmatch(r"\d{6}", json.loads(options["body"])["dataField"]["otp"])
            return UpstreamResponse(200, {}, json.dumps({"code": 0}).encode())
        if step == 7:
            return UpstreamResponse(200, {}, b'<form action="https://login.microsoftonline.com/sso"><input name="SAMLResponse" value="response"></form>')
        if step == 8:
            assert options["headers"]["User-Agent"] == IE_UA
            return UpstreamResponse(200, {}, b'$Config={"urlPost":"https://mail.xjtlu.edu.cn/owa/","sFT":"flow","sFTName":"flowToken"};')
        return UpstreamResponse(200, {}, b"mail", ["X-OWA-CANARY=canary; Path=/; Secure"])

    session = await login(
        {"XJTLU_USERNAME": "test", "XJTLU_PASSWORD": "test", "XJTLU_OTP_URL": "otpauth://totp?secret=JBSWY3DPEHPK3PXP"},
        fetcher,
    )
    assert session.canary() == "canary"
    assert steps["n"] == 9
    assert HOME.startswith("https://mail.xjtlu.edu.cn/")


@pytest.mark.asyncio
async def test_waf_status_fails_explicitly():
    async def fetcher(url, options):
        return UpstreamResponse(412, {}, b"challenge")

    with pytest.raises(MailError, match="WAF"):
        await Session(fetcher).request("https://uim.xjtlu.edu.cn/")
