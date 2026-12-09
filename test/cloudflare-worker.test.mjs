import { test } from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { bundle } from '../scripts/build.mjs';
await bundle('cloudflare/worker.js', '.local-build/cf-worker-test.mjs');
const { default: worker } = await import('../.local-build/cf-worker-test.mjs');

const token = 'T'.repeat(40);
const post = (path, headers = {}) => new Request(`https://worker.invalid${path}`, { method: 'POST',
  headers: { 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream', ...headers },
  body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list', params: {} }) });

test('Cloudflare worker serves only /mcp and /mcp/<token>', async () => {
  const env = { MCP_AUTH_TOKEN: token };
  for (const path of ['/', '/mcp/', '/mcp/short', `/mcp/${token}/extra`, `/other/${token}`, `/mcp/${'a'.repeat(31)}!`]) {
    const response = await worker.fetch(post(path), env);
    assert.equal(response.status, 404, path);
    assert.equal(response.headers.get('cache-control'), 'no-store');
  }
  assert.equal((await worker.fetch(post('/mcp'), env)).status, 401);
  assert.equal((await worker.fetch(post(`/mcp/${'x'.repeat(40)}`), env)).status, 401);
  for (const request of [post('/mcp', { Authorization: `Bearer ${token}` }), post(`/mcp/${token}`), post(`/mcp/${token}`, { Authorization: 'Bearer wrong' })]) {
    const response = await worker.fetch(request, env);
    assert.equal(response.status, 200);
    assert.ok((await response.json()).result.tools.length);
  }
});

test('Cloudflare worker rewrites the token path and adapts the KV binding', async () => {
  // Bundle the worker with the MCP handler replaced, to see exactly what it is handed.
  const { outputFiles: [file] } = await build({ entryPoints: ['cloudflare/worker.js'], bundle: true, write: false, format: 'esm', logLevel: 'silent',
    plugins: [{ name: 'stub-server', setup(b) {
      b.onResolve({ filter: /\/src\/server\.js$/ }, () => ({ path: 'server', namespace: 'stub' }));
      b.onLoad({ filter: /.*/, namespace: 'stub' }, () => ({ contents: 'export const handleRequest = (request, env) => ({ request, env });' }));
    } }] });
  const { default: stubbed } = await import(`data:text/javascript;base64,${Buffer.from(file.contents).toString('base64')}`);
  const puts = [];
  const binding = { get: async key => `value:${key}`, put: async (...args) => { puts.push(args); } };

  const seen = await stubbed.fetch(post(`/mcp/${token}?x=1`), { MCP_AUTH_TOKEN: token, SESSION_KV: binding, SESSION_CACHE_KEY: 'k' });
  assert.equal(seen.request.url, 'https://worker.invalid/mcp?x=1');
  assert.equal(seen.request.method, 'POST');
  assert.equal(seen.request.headers.get('authorization'), `Bearer ${token}`);
  assert.equal((await seen.request.json()).method, 'tools/list');
  assert.deepEqual(Object.keys(seen.env).sort(), ['MCP_AUTH_TOKEN', 'SESSION_CACHE_KEY', 'XJTLU_SESSION_KV']);
  assert.equal(await seen.env.XJTLU_SESSION_KV.get('a'), 'value:a');
  await seen.env.XJTLU_SESSION_KV.put('a', 'b', Date.now() + 3_600_000);
  await seen.env.XJTLU_SESSION_KV.put('c', 'd', Date.now() - 1000);
  assert.deepEqual(puts.map(([key, value]) => [key, value]), [['a', 'b'], ['c', 'd']]);
  assert.ok(puts[0][2].expirationTtl > 3590 && puts[0][2].expirationTtl <= 3600);
  assert.equal(puts[1][2].expirationTtl, 60);

  // The session cache keys its in-memory reuse on the KV object's identity.
  const again = await stubbed.fetch(post('/mcp'), { SESSION_KV: binding, SESSION_CACHE_KEY: 'k' });
  assert.equal(again.env.XJTLU_SESSION_KV, seen.env.XJTLU_SESSION_KV);
  assert.equal(again.request.headers.get('authorization'), null);

  // Without the encryption key the binding is dropped and sessions stay in memory.
  const plain = await stubbed.fetch(post('/mcp'), { MCP_AUTH_TOKEN: token, SESSION_KV: binding });
  assert.deepEqual(Object.keys(plain.env), ['MCP_AUTH_TOKEN']);
});
