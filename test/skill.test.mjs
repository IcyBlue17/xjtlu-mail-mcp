import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { bundle } from '../scripts/build.mjs';
await bundle('src/server.js', '.local-build/skill-test.mjs');
const { handleRequest } = await import('../.local-build/skill-test.mjs');
test('all 17 packaged examples pass the real MCP schema without accessing a mailbox', async () => {
  const examples = JSON.parse(await readFile('skills/xjtlu-mail/references/examples.json', 'utf8'));
  const token = 'example-validation-token'.repeat(2);
  const calls = [];
  const client = Object.fromEntries(['list', 'read', 'listFolders', 'stats', 'attachment', 'send', 'reference', 'update', 'move', 'remove']
    .map(name => [name, async (...args) => { calls.push({ name, args }); return { items: [], attachments: [], folders: [], responses: [] }; }]));
  const rpc = async (method, params) => {
    const r = await handleRequest(new Request('https://test.invalid/mcp', { method: 'POST',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream' },
      body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }),
    }), { MCP_AUTH_TOKEN: token }, async () => client);
    assert.equal(r.status, 200);
    return (await r.json()).result;
  };
  const live = await rpc('tools/list', {});
  assert.deepEqual(new Set(examples.map(e => e.tool)), new Set(live.tools.map(t => t.name)));
  for (const example of examples) {
    const result = await rpc('tools/call', { name: example.tool, arguments: example.arguments });
    assert.ok(!result.isError, `${example.tool}: ${JSON.stringify(result)}`);
  }
  assert.equal(calls.length, 17);
  assert.equal(calls.find(c => c.name === 'send').args[1], true, 'draft example must save only');
});
