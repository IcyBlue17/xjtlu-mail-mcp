import test from 'node:test';
import assert from 'node:assert/strict';
import { bundle } from '../scripts/build.mjs';
await bundle('src/cloudflare-kv.js', '.local-build/cf-kv-test.mjs');
const { cloudflareKV } = await import('../.local-build/cf-kv-test.mjs');
const env = { CF_ACCOUNT_ID: 'a'.repeat(32), CF_KV_NAMESPACE_ID: 'b'.repeat(32), CF_KV_API_TOKEN: 'test-token' };
test('Cloudflare REST get/put uses scoped path, bearer, expiry and no redirects', async () => {
  const calls = [];
  const kv = cloudflareKV(env, async (url, options) => { calls.push({ url, ...options }); return new Response(options.method === 'GET' ? 'encrypted' : '{"success":true}'); });
  assert.equal(await kv.get('a/b'), 'encrypted');
  await kv.put('key', 'ciphertext', Date.now() + 3600000);
  assert.ok(calls[0].url.endsWith('/a%2Fb'));
  assert.equal(calls[0].headers.Authorization, 'Bearer test-token');
  assert.equal(calls[0].redirect, 'error');
  assert.equal(calls[1].body, 'ciphertext');
  assert.ok(Number(new URL(calls[1].url).searchParams.get('expiration_ttl')) <= 3600);
});
test('only missing keys are misses; authentication, namespace and network errors fail closed', async () => {
  assert.equal(await cloudflareKV(env, async () => new Response('{"errors":[{"code":10009}]}', {status:404})).get('missing'), null);
  for (const status of [401,403,404,429,500]) await assert.rejects(cloudflareKV(env, async () => new Response('{}', {status})).get('key'), /Cloudflare KV request failed/);
  await assert.rejects(cloudflareKV(env, async () => { throw new Error('secret'); }).get('key'), /Cloudflare KV request failed/);
  assert.equal(cloudflareKV({}), undefined);
  assert.throws(() => cloudflareKV({ CF_KV_API_TOKEN: 'test' }), /Configure/);
});
