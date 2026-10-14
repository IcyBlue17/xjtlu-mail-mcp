import { mkdir, readFile, writeFile, copyFile, rm } from 'node:fs/promises';
import { execFileSync } from 'node:child_process';
import { resolve } from 'node:path';
import { randomBytes } from 'node:crypto';
import { bundle } from './build.mjs';

export async function packageSkill(output = 'dist') {
  await mkdir('.local-build', { recursive: true });
  await bundle('src/server.js', '.local-build/skill-schema.mjs');
  const { handleRequest } = await import(resolve('.local-build/skill-schema.mjs'));
  const token = randomBytes(32).toString('hex');
  const response = await handleRequest(new Request('https://schema.invalid/mcp', {
    method: 'POST', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list', params: {} }),
  }), { MCP_AUTH_TOKEN: token }, () => { throw new Error('Schema export must not access a mailbox'); });
  const data = await response.json();
  if (response.status !== 200 || !data.result?.tools?.length) throw new Error('MCP schema export failed');
  const base = 'skills/xjtlu-mail';
  await writeFile(`${base}/references/tools.json`, JSON.stringify(data.result, null, 2) + '\n');
  // Explicit allowlist keeps credentials and build artifacts out of the public skill package.
  const files = ['SKILL.md', 'agents/openai.yaml', 'assets/mcp-config.example.json',
    'references/connection.md', 'references/reading.md', 'references/writing.md', 'references/examples.json', 'references/tools.json'];
  await rm(`${output}/skills/xjtlu-mail`, { recursive: true, force: true });
  for (const file of files) {
    const destination = `${output}/skills/xjtlu-mail/${file}`;
    await mkdir(resolve(destination, '..'), { recursive: true });
    await copyFile(`${base}/${file}`, destination);
    const text = await readFile(destination, 'utf8');
    for (const key of ['CF_KV_API_TOKEN', 'SESSION_CACHE_KEY', 'XJTLU_PASSWORD', 'XJTLU_OTP_URL', 'MCP_AUTH_TOKEN']) {
      if (process.env[key] && text.includes(process.env[key])) throw new Error(`Secret detected in skill file: ${file}`);
    }
  }
  const archive = resolve(output, 'xjtlu-mail-skill.zip');
  await rm(archive, { force: true });
  execFileSync('zip', ['-q', archive, ...files.map(f => `xjtlu-mail/${f}`)], { cwd: `${output}/skills` });
  console.log(`Packaged ${files.length} files and ${data.result.tools.length} tool schemas: ${archive}`);
}
if (process.argv[1] === new URL(import.meta.url).pathname) await packageSkill();
