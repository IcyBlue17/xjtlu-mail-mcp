import { execFileSync } from 'node:child_process';
import { readFileSync, existsSync } from 'node:fs';
import { parseEnv } from 'node:util';
import { fileURLToPath } from 'node:url';

export function checkContent(path, content, known = {}) {
  const problems = [];
  if (/(^|\/)(?:\.env(?:\..*)?|\.edgeone|\.generated|\.local-build|node_modules|dist|\.DS_Store)(?:\/|$)/.test(path) && path !== '.env.example') problems.push('private/generated path');
  if (/\.(?:pem|key|p12|pfx|log)$/i.test(path)) problems.push('credential or log file');
  for (const [name, value] of Object.entries(known)) {
    if (value && value.length >= 8 && content.includes(value)) problems.push(`known private value: ${name}`);
  }
  if (/-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/.test(content)) problems.push('private key');
  if (/\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|AKIA[A-Z0-9]{16})\b/.test(content)) problems.push('access token pattern');
  const otpVector = new Set(['test/core.test.mjs', 'python/tests/test_auth.py', 'python/tests/test_protocol.py']);
  for (const match of content.matchAll(/otpauth:\/\/[^\s"'`<>]+/g)) {
    const secret = match[0].match(/[?&]secret=([^&\s]+)/)?.[1];
    if (secret && /^[A-Z2-7]{16,}$/i.test(secret) && !otpVector.has(path)) problems.push('OTP seed outside test vectors');
  }
  return problems;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const files = execFileSync('git', ['ls-files', '-z'], { encoding: 'utf8' }).split('\0').filter(Boolean);
  if (!files.length) throw new Error('No tracked files: stage intended source files before scanning');
  const local = existsSync('.env') ? parseEnv(readFileSync('.env', 'utf8')) : {};
  const known = Object.fromEntries(['XJTLU_USERNAME', 'CF_KV_API_TOKEN', 'SESSION_CACHE_KEY', 'XJTLU_PASSWORD', 'XJTLU_OTP_URL', 'XJTLU_EMAIL', 'MCP_AUTH_TOKEN', 'EDGEONE_API_TOKEN']
    .map(key => [key, process.env[key] || local[key] || '']));
  try { known.OTP_SEED = new URL(known.XJTLU_OTP_URL).searchParams.get('secret') || ''; } catch {}
  let failed = false;
  for (const path of files) {
    const staged = execFileSync('git', ['show', `:${path}`], { maxBuffer: 10 * 1024 * 1024 }).toString('utf8');
    const working = existsSync(path) ? readFileSync(path, 'utf8') : '';
    const problems = [...new Set([...checkContent(path, staged, known), ...checkContent(path, working, known)])];
    if (problems.length) { console.error(`${path}: ${problems.join(', ')}`); failed = true; }
  }
  if (failed) process.exitCode = 1;
  else console.log(`Public-source scan passed for ${files.length} tracked files (index and working tree). No secret values printed.`);
}
