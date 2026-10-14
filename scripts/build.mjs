import { build } from 'esbuild';
import { mkdir, rm, copyFile } from 'node:fs/promises';
import { packageSkill } from './package-skill.mjs';
export const secureRng = {
  name: 'webcrypto-rsa-random',
  setup(build) {
    // JSEncrypt's browser RNG falls back to Math.random on workers; require Web Crypto instead.
    build.onLoad({ filter: /jsencrypt\/lib\/lib\/jsbn\/rng\.js$/ }, () => ({
      contents: 'export class SecureRandom { nextBytes(out) { const bytes = crypto.getRandomValues(new Uint8Array(out.length)); for (let i=0; i<out.length; i++) out[i]=bytes[i]; } }',
      loader: 'js',
    }));
  },
};
export async function bundle(entry, outfile) {
  return build({ entryPoints: [entry], outfile, bundle: true, minify: true, format: 'esm', platform: 'browser', target: 'es2022',
    plugins: [secureRng], metafile: true, logLevel: 'warning' });
}
if (process.argv[1] === new URL(import.meta.url).pathname) {
  await rm('dist', { recursive: true, force: true });
  await mkdir('dist', { recursive: true });
  await mkdir('.generated', { recursive: true });
  await bundle('src/edge.js', '.generated/mcp.js');
  await copyFile('public/index.html', 'dist/index.html');
  await packageSkill();
  console.log('Built dist/index.html and .generated/mcp.js.');
}
