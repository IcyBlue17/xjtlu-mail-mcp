import test from 'node:test';
import assert from 'node:assert/strict';
import { bundle } from '../scripts/build.mjs';
await bundle('src/session-cache.js', '.local-build/cache-test.mjs');
await bundle('src/auth.js', '.local-build/cache-auth-test.mjs');
await bundle('src/mail.js', '.local-build/cache-mail-test.mjs');
const { createSessionCache } = await import('../.local-build/cache-test.mjs');
const { Session, HOME } = await import('../.local-build/cache-auth-test.mjs');
const { MailClient } = await import('../.local-build/cache-mail-test.mjs');

const secret = 'a'.repeat(64);
function setup() {
  const records = new Map();
  const kv = { get: async k => records.get(k) ?? null, put: async (k, v) => { records.set(k, v); } };
  const env = { XJTLU_USERNAME: 'test', SESSION_CACHE_KEY: secret, XJTLU_SESSION_KV: kv };
  let logins = 0;
  const login = async () => { logins++; const s = new Session(); s.jar.setCookieSync('X-OWA-CANARY=private-cookie; Secure; Path=/', HOME); return s; };
  return { records, kv, env, login, count: () => logins };
}
test('singleflight and encrypted cross-isolate restore without login', async () => {
  const x = setup(), cache = createSessionCache(x.login);
  const [a, b] = await Promise.all([cache(x.env), cache(x.env)]);
  assert.equal(a, b); assert.equal(x.count(), 1);
  assert.ok(![...x.records.values()].join('').includes('private-cookie'));
  const restored = await createSessionCache(x.login)(x.env);
  assert.equal(restored.canary(), 'private-cookie'); assert.equal(x.count(), 1);
  assert.equal(restored.cacheStatus.source, 'kv');
});
test('rotated cookies persist and old-session revocation preserves a new login', async () => {
  const x = setup(), cache = createSessionCache(x.login), old = await cache(x.env);
  old.jar.setCookieSync('X-OWA-CANARY=rotated; Secure; Path=/', HOME); await old.persist();
  assert.equal((await createSessionCache(x.login)(x.env)).canary(), 'rotated');
  await old.invalidate();
  const fresh = await cache(x.env); assert.equal(x.count(), 2);
  await old.invalidate();
  const restored = await createSessionCache(x.login)(x.env);
  assert.equal(restored.canary(), fresh.canary()); assert.equal(x.count(), 2);
});
test('expiry and credential changes cause fresh login', async () => {
  const x = setup(); let time = Date.now(); const cache = createSessionCache(x.login, () => time);
  await cache(x.env); time += 16 * 60 * 1000; await cache(x.env); assert.equal(x.count(), 1);
  time += 8 * 60 * 60 * 1000; await cache(x.env); assert.equal(x.count(), 2);
  await cache({ ...x.env, XJTLU_PASSWORD: 'changed' }); assert.equal(x.count(), 3);
});
test('bad configuration, corrupted records and KV read errors do not cause login storms', async () => {
  const x = setup();
  await assert.rejects(createSessionCache(x.login)({ ...x.env, SESSION_CACHE_KEY: '' }), /Configure/);
  await assert.rejects(createSessionCache(x.login)({ ...x.env, XJTLU_SESSION_KV: undefined }), /no KV backend/);
  await createSessionCache(x.login)(x.env);
  const key = [...x.records.keys()][0]; x.records.set(key, 'corrupt');
  await assert.rejects(createSessionCache(x.login)(x.env), /invalid/);
  x.kv.get = async () => { throw new Error('private upstream info'); };
  await assert.rejects(createSessionCache(x.login)(x.env), /KV read failed/);
  assert.equal(x.count(), 1);
});
test('OWA expiry revokes session once and never replays the operation', async () => {
  let calls = 0, revoked = 0;
  const client = new MailClient({ canary: () => 'test', request: async () => { calls++; return { status: 440 }; }, invalidate: async () => { revoked++; } });
  await assert.rejects(client.call('CreateItem', {}), /OWA_SESSION_EXPIRED/);
  assert.equal(calls, 1); assert.equal(revoked, 1);
});
test('KV write failure does not discard successful mailbox writes', async () => {
  const x = setup(); const session = await createSessionCache(x.login)(x.env);
  x.kv.put = async () => { throw new Error('storage unavailable'); };
  session.jar.setCookieSync('X-OWA-CANARY=rotated; Path=/; Secure', HOME);
  session.request = async () => ({ status: 200, text: JSON.stringify({ Body: { ResponseMessages: { Items: [{ ResponseCode: 'NoError' }] } } }) });
  assert.equal((await new MailClient(session).call('CreateItem', {}))[0].ResponseCode, 'NoError');
  assert.equal(session.cacheStatus.persisted, false);
});

test('warm mailbox calls do not read or write KV just because cookies were accessed', async () => {
  const x = setup(); let reads = 0, writes = 0;
  const get = x.kv.get, put = x.kv.put;
  x.kv.get = async k => { reads++; return get(k); };
  x.kv.put = async (k,v) => { writes++; return put(k,v); };
  const cache = createSessionCache(x.login); const session = await cache(x.env);
  const initial = { reads, writes };
  session.jar.getCookieStringSync(HOME); session.canary(); await session.persist();
  assert.equal(await cache(x.env), session);
  assert.deepEqual({ reads, writes }, initial);
});
