import { createServer } from 'node:http';
import { bundle } from './build.mjs';
await bundle('src/server.js', '.local-build/local-server.mjs');
const { handleRequest } = await import('../.local-build/local-server.mjs');
const server = createServer(async (req, res) => {
  try {
    if (req.url !== '/mcp') { res.writeHead(404).end(); return; }
    const request = new Request(`http://127.0.0.1:8787${req.url}`, { method: req.method, headers: req.headers,
      ...(!['GET', 'HEAD'].includes(req.method) ? { body: req, duplex: 'half' } : {}) });
    const result = await handleRequest(request, process.env);
    res.writeHead(result.status, Object.fromEntries(result.headers));
    res.end(new Uint8Array(await result.arrayBuffer()));
  } catch { res.writeHead(500).end('Request failed'); }
});
server.listen(8787, '127.0.0.1', () => console.log('MCP: http://127.0.0.1:8787/mcp'));
