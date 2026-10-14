import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
const url = process.argv[2] || 'http://127.0.0.1:8787/mcp';
const client = new Client({ name: 'xjtlu-mail-smoke', version: '1.0.0' });
try {
  await client.connect(new StreamableHTTPClientTransport(new URL(url), { requestInit: { headers: { Authorization: `Bearer ${process.env.MCP_AUTH_TOKEN}`, ...(process.env.MCP_PLATFORM_COOKIE ? { Cookie: process.env.MCP_PLATFORM_COOKIE } : {}) } } }));
  const { tools } = await client.listTools();
  console.log(`MCP connected; ${tools.length} tools.`);
  const stats = await client.callTool({ name: 'folder_stats', arguments: { folder: 'inbox' } });
  if (stats._meta?.sessionCache) console.log('Session cache:', JSON.stringify(stats._meta.sessionCache));
  if (stats.isError) throw new Error(stats.content[0].text);
  const titles = await client.callTool({ name: 'list_mail_titles', arguments: { limit: 1 } });
  if (titles.isError) throw new Error(titles.content[0].text);
  const data = JSON.parse(titles.content[0].text);
  if (data.items[0]) {
    const read = await client.callTool({ name: 'read_message', arguments: { item_id: data.items[0].item_id } });
    if (read.isError) throw new Error(read.content[0].text);
  }
  console.log('Live MCP: stats, titles and read passed; no writes performed.');
} catch (error) { console.error(error.message); process.exitCode = 1; }
finally { await client.close(); }
