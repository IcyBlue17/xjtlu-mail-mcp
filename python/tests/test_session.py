import time

import pytest

from auth import HOME, Session
from errors import MailError
from mail import MailClient
from session_cache import create_session_cache

SECRET = "a" * 64


class MemoryKV:
    def __init__(self):
        self.records = {}

    async def get(self, key):
        return self.records.get(key)

    async def put(self, key, value, expires=None):
        self.records[key] = value


def setup():
    kv = MemoryKV()
    env = {"XJTLU_USERNAME": "test", "SESSION_CACHE_KEY": SECRET, "XJTLU_SESSION_KV": kv}
    state = {"logins": 0}

    async def login(_env):
        state["logins"] += 1
        session = Session(None)
        session.jar.set_cookie("X-OWA-CANARY=private-cookie; Secure; Path=/", HOME)
        return session

    return kv, env, login, state


@pytest.mark.asyncio
async def test_singleflight_and_encrypted_restore_without_login():
    kv, env, login, state = setup()
    cache = create_session_cache(login)
    first, second = await _gather(cache(env), cache(env))
    assert first is second and state["logins"] == 1
    assert "private-cookie" not in "".join(kv.records.values())
    restored = await create_session_cache(login)(env)
    assert restored.canary() == "private-cookie"
    assert state["logins"] == 1
    assert restored.cacheStatus["source"] == "kv"


@pytest.mark.asyncio
async def test_rotation_and_revocation_keep_the_new_login():
    kv, env, login, state = setup()
    cache = create_session_cache(login)
    old = await cache(env)
    old.jar.set_cookie("X-OWA-CANARY=rotated; Secure; Path=/", HOME)
    await old.persist()
    assert (await create_session_cache(login)(env)).canary() == "rotated"
    await old.invalidate()
    fresh = await cache(env)
    assert state["logins"] == 2
    await old.invalidate()
    restored = await create_session_cache(login)(env)
    assert restored.canary() == fresh.canary()
    assert state["logins"] == 2


@pytest.mark.asyncio
async def test_expiry_and_credential_changes_login_again():
    _kv, env, login, state = setup()
    clock = {"now": int(time.time() * 1000)}
    cache = create_session_cache(login, now=lambda: clock["now"])
    await cache(env)
    clock["now"] += 16 * 60 * 1000
    await cache(env)
    assert state["logins"] == 1
    clock["now"] += 8 * 60 * 60 * 1000
    await cache(env)
    assert state["logins"] == 2
    await cache({**env, "XJTLU_PASSWORD": "changed"})
    assert state["logins"] == 3


@pytest.mark.asyncio
async def test_bad_configuration_and_kv_errors_do_not_login_again():
    kv, env, login, state = setup()
    with pytest.raises(MailError, match="Configure"):
        await create_session_cache(login)({**env, "SESSION_CACHE_KEY": ""})
    with pytest.raises(MailError, match="no KV backend"):
        await create_session_cache(login)({**env, "XJTLU_SESSION_KV": None})
    await create_session_cache(login)(env)
    key = next(iter(kv.records))
    kv.records[key] = "corrupt"
    with pytest.raises(MailError, match="invalid"):
        await create_session_cache(login)(env)
    async def broken(_key):
        raise RuntimeError("private upstream info")
    kv.get = broken
    with pytest.raises(MailError, match="KV read failed"):
        await create_session_cache(login)(env)
    assert state["logins"] == 1
    assert "private upstream info" not in "".join(str(error) for error in [])


@pytest.mark.asyncio
async def test_kv_write_failure_does_not_discard_a_completed_mail_call():
    kv, env, login, _state = setup()
    session = await create_session_cache(login)(env)

    async def fail(key, value, expires=None):
        raise RuntimeError("storage unavailable")

    kv.put = fail
    session.jar.set_cookie("X-OWA-CANARY=rotated; Path=/; Secure", HOME)

    async def request(url, **kwargs):
        class Response:
            status = 200
            text = '{"Body":{"ResponseMessages":{"Items":[{"ResponseCode":"NoError"}]}}}'
        return Response()

    session.request = request
    assert (await MailClient(session).call("CreateItem", {}))[0]["ResponseCode"] == "NoError"
    assert session.cacheStatus["persisted"] is False


@pytest.mark.asyncio
async def test_warm_calls_do_not_touch_kv_just_because_cookies_were_read():
    kv, env, login, _state = setup()
    state = {"reads": 0, "writes": 0}
    original_get, original_put = kv.get, kv.put

    async def get(key):
        state["reads"] += 1
        return await original_get(key)

    async def put(key, value, expires=None):
        state["writes"] += 1
        return await original_put(key, value, expires)

    kv.get, kv.put = get, put
    cache = create_session_cache(login)
    session = await cache(env)
    initial = dict(state)
    session.jar.get_cookie_string(HOME)
    session.canary()
    await session.persist()
    assert await cache(env) is session
    assert state == initial


async def _gather(*coros):
    import asyncio
    return await asyncio.gather(*coros)
