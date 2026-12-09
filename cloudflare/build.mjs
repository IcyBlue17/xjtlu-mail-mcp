import { mkdir } from 'node:fs/promises';
import { bundle } from '../scripts/build.mjs';

// Same bundler settings as the EdgeOne build; Wrangler uploads the result as-is (no_bundle).
await mkdir('.generated', { recursive: true });
await bundle('cloudflare/worker.js', '.generated/cf-worker.js');
console.log('Built .generated/cf-worker.js.');
