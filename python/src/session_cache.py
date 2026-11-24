import asyncio
import hashlib
import json
import time

from auth import HOME, Session, login
from cookies import CookieJar
from crypto_backend import default_crypto
from errors import MailError
from kv import cloudflare_kv
from logging_util import emit

_MAX_AGE = 8 * 60 * 60 * 1000
_MEMORY = 15 * 60 * 1000
_HEX_KEY = __import__("re").compile(r"^[a-f0-9]{64}$", __import__("re").I)


def _now():
    return int(time.time() * 1000)


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _hex(data):
    return data.hex()


class _KVMap:
    """Test double shape: object with async get/put, matching the JS KV binding used in unit tests."""

    def __init__(self, get, put):
        self.get = get
        self.put = put


def create_session_cache(login_session=None, now=None, crypto=None, fetcher=None):
    clock = now or _now
    cipher = crypto or default_crypto()
    cached = {"entry": None}
    remote = {"config": None, "kv": None}
    rejected = {}

    async def get_session(env):
        config = _dumps([env.get("CF_ACCOUNT_ID"), env.get("CF_KV_NAMESPACE_ID"), env.get("CF_KV_API_TOKEN")])
        if config != remote["config"]:
            remote["kv"] = cloudflare_kv(env, fetcher, clock)
            remote["config"] = config
        binding = env.get("XJTLU_SESSION_KV")
        if binding is not None and type(binding).__name__.startswith("Js"):
            from kv import BindingKV
            binding = BindingKV(binding, clock)
        kv = remote["kv"] or binding
        if kv is not None and (not _HEX_KEY.fullmatch(env.get("SESSION_CACHE_KEY") or "") or not callable(getattr(kv, "get", None)) or not callable(getattr(kv, "put", None))):
            raise MailError("Configure XJTLU_SESSION_KV and a 64-hex-character SESSION_CACHE_KEY.")
        if kv is None and env.get("SESSION_CACHE_KEY"):
            raise MailError("SESSION_CACHE_KEY is set but no KV backend is configured.")
        identity = _dumps([env.get("XJTLU_USERNAME"), env.get("XJTLU_PASSWORD"), env.get("XJTLU_OTP_URL"), env.get("XJTLU_EMAIL"), env.get("SESSION_CACHE_KEY")])
        key = "owa_v1_" + hashlib.sha256(identity.encode()).hexdigest()
        current = cached["entry"]
        if current and current["key"] == key and current["kv"] is kv and current["until"] > clock():
            return await current["promise"]
        entry = {"key": key, "kv": kv, "until": clock() + _MEMORY, "promise": None}
        cached["entry"] = entry

        async def load():
            expired = [item for item, until in rejected.items() if until <= clock()]
            for item in expired:
                rejected.pop(item, None)
            key_bytes = bytes.fromhex(env["SESSION_CACHE_KEY"]) if kv is not None else None

            async def read(name):
                try:
                    return await kv.get(name)
                except Exception as error:
                    raise MailError("Session KV read failed; login was not retried.") from error

            started = clock()
            record = None
            session = None
            if kv is not None:
                raw = await read(key)
                if raw is not None:
                    try:
                        if not isinstance(raw, str) or len(raw) > 256000:
                            raise ValueError("record")
                        iv_hex, ciphertext_hex = raw.split(".")
                        if not __import__("re").fullmatch(r"[a-f0-9]{24}", iv_hex) or not __import__("re").fullmatch(r"[a-f0-9]+", ciphertext_hex) or len(ciphertext_hex) % 2:
                            raise ValueError("record")
                        decoded = await cipher.decrypt(key_bytes, bytes.fromhex(iv_hex), key.encode(), bytes.fromhex(ciphertext_hex))
                        record = json.loads(decoded)
                        if record.get("version") != 1 or not __import__("re").fullmatch(r"[a-f0-9]{32}", record.get("id", "")) or not isinstance(record.get("expires"), (int, float)) or record["expires"] > clock() + _MAX_AGE:
                            raise ValueError("record")
                        session = Session(fetcher)
                        session.jar = CookieJar.deserialize(record["jar"])
                    except MailError:
                        raise
                    except Exception as error:
                        raise MailError("Session KV record is invalid; clear this cache record or rotate SESSION_CACHE_KEY.") from error
                    revoked = rejected.get(record["id"]) is not None or await read(f"{key}_revoked_{record['id']}")
                    if record["expires"] <= clock() or not session.canary() or revoked:
                        session = None
            restore_ms = max(0, clock() - started)
            source = "kv" if session is not None else "login"
            if session is None:
                starter = login_session or (lambda environment: login(environment, fetcher, rng=cipher.random, now=clock))
                session = await starter(env)
                if not isinstance(session, Session):
                    raise MailError("Login did not return a session.")
                record = {"version": 1, "id": cipher.random(16).hex(), "expires": clock() + _MAX_AGE}
            entry["until"] = min(entry["until"], record["expires"])
            state = {"saved": None, "revoked": False}
            session.cacheStatus = {"source": source, "shared": bool(kv), "persisted": False, "restoreMs": restore_ms}

            def snapshot():
                payload = session.jar.serialize()
                for cookie in payload["cookies"]:
                    cookie.pop("lastAccessed", None)
                return _dumps(payload)

            async def persist():
                if kv is None or state["revoked"]:
                    return
                jar = snapshot()
                if jar == state["saved"]:
                    return
                try:
                    iv = cipher.random(12)
                    body = _dumps({**record, "jar": json.loads(jar)}).encode()
                    ciphertext = await cipher.encrypt(key_bytes, iv, key.encode(), body)
                    value = f"{_hex(iv)}.{_hex(ciphertext)}"
                    if len(value) > 256000:
                        raise MailError("Session snapshot too large")
                    await kv.put(key, value, record["expires"])
                    state["saved"] = jar
                    session.cacheStatus["persisted"] = True
                except Exception:
                    session.cacheStatus["persisted"] = False
                    emit("warning", "session_kv_write_failed", key_prefix=key[:12])

            async def invalidate():
                state["revoked"] = True
                rejected[record["id"]] = record["expires"]
                if cached["entry"] is entry:
                    cached["entry"] = None
                if kv is not None:
                    try:
                        await kv.put(f"{key}_revoked_{record['id']}", str(record["expires"]), record["expires"])
                    except Exception:
                        emit("warning", "session_kv_revocation_failed", key_prefix=key[:12])

            session.persist = persist
            session.invalidate = invalidate
            if source == "kv":
                state["saved"] = snapshot()
                session.cacheStatus["persisted"] = True
            else:
                await session.persist()
            return session

        task = asyncio.ensure_future(_guard(load, entry, cached))
        entry["promise"] = task
        return await task

    return get_session


async def _guard(load, entry, cached):
    try:
        return await load()
    except Exception:
        if cached["entry"] is entry:
            cached["entry"] = None
        raise
