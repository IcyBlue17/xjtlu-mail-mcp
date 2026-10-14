import { bundle } from './build.mjs';
await bundle('src/mail.js', '.local-build/smoke-mail.mjs');
const { getClient } = await import('../.local-build/smoke-mail.mjs');
try {
  const client = await getClient(process.env);
  const stats = await client.stats({ folder: 'inbox' });
  const list = await client.list({ folder: 'inbox', offset: 0, limit: 2 });
  const titles = await client.list({ folder: 'inbox', offset: 0, limit: 2 }, true);
  const folders = await client.listFolders({ offset: 0, limit: 10 });
  let detail;
  if (list.items[0]) detail = await client.read({ item_id: list.items[0].item_id, body_type: 'Text' });
  console.log(JSON.stringify({ login: true, stats: !!stats.folders.length, list: list.items.length, titles: titles.items.length,
    folders: folders.folders.length, read: !!detail, bodyLength: detail?.body.length, hasMore: list.has_more }));
} catch (error) { console.error(error.name === 'Error' ? error.message : 'Read-only smoke test failed'); process.exitCode = 1; }
