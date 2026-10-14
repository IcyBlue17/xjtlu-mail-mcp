import { test } from 'node:test';
import assert from 'node:assert/strict';
import { checkContent } from '../scripts/check-public.mjs';
test('public scan rejects private paths, known values, private keys and embedded credentials', () => {
  assert.ok(checkContent('.edgeone/function.js', '').length);
  assert.ok(checkContent('.env', '').length);
  assert.ok(checkContent('README.md', 'synthetic-sensitive-value', { password: 'synthetic-sensitive-value' }).length);
  assert.ok(checkContent('notes.txt', '-----BEGIN ' + 'PRIVATE KEY-----').length);
  assert.ok(checkContent('notes.txt', 'ghp_' + 'x'.repeat(36)).length);
  assert.ok(checkContent('notes.txt', 'otpauth://totp?secret=' + 'A'.repeat(32)).length);
  assert.deepEqual(checkContent('.env.example', 'XJTLU_PASSWORD=\nMCP_AUTH_TOKEN=YOUR_MCP_AUTH_TOKEN'), []);
  assert.deepEqual(checkContent('src/auth.js', 'const password = env.XJTLU_PASSWORD;'), []);
});
