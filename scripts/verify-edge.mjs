import assert from 'node:assert/strict';
import { readFile, readdir, stat, chmod } from 'node:fs/promises';
const meta = JSON.parse(await readFile('.edgeone/edge-functions/config.json', 'utf8'));
const route = meta.routes.find(r => r.src === '^/mcp$');
assert.ok(route, 'Missing /mcp function route');
assert.ok(!route.methods || ['GET', 'POST', 'DELETE', 'OPTIONS'].every(m => route.methods.includes(m)), 'Incomplete HTTP methods');
const inspect = async path => {
  for (const name of await readdir(path)) {
    const file = `${path}/${name}`;
    if ((await stat(file)).isDirectory()) await inspect(file);
    else {
      const content = await readFile(file, 'utf8');
      for (const key of ['CF_KV_API_TOKEN', 'SESSION_CACHE_KEY', 'XJTLU_PASSWORD', 'XJTLU_OTP_URL', 'MCP_AUTH_TOKEN']) {
        if (process.env[key]) assert.ok(!content.includes(process.env[key]), `Secret in static file: ${file}`);
      }
    }
  }
};
await inspect('.edgeone/assets');
await chmod('.edgeone/edge-functions/index.js', 0o600);
console.log('EdgeOne routes and static assets verified.');
