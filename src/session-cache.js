import { CookieJar } from 'tough-cookie';
import { login, Session, MailError } from './auth.js';
import { cloudflareKV } from './cloudflare-kv.js';

const encoder = new TextEncoder();
const hex = bytes => Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, '0')).join('');
const bytes = value => Uint8Array.from(value.match(/../g) || [], h => parseInt(h, 16));
const MAX_AGE = 8 * 60 * 60 * 1000;

// A factory keeps independent edge isolates testable without sharing their memory cache.
export function createSessionCache(loginSession = login, now = Date.now) {
  let cached;
  let remoteConfig, remoteKV;
  const rejected = new Map();
  return async function getSession(env) {
    const config = JSON.stringify([env.CF_ACCOUNT_ID, env.CF_KV_NAMESPACE_ID, env.CF_KV_API_TOKEN]);
    if (config !== remoteConfig) { remoteKV = cloudflareKV(env); remoteConfig = config; }
    const kv = remoteKV || env.XJTLU_SESSION_KV;
    if (kv && (!/^[a-f0-9]{64}$/i.test(env.SESSION_CACHE_KEY || '') || typeof kv.get !== 'function' || typeof kv.put !== 'function')) {
      throw new MailError('Configure XJTLU_SESSION_KV and a 64-hex-character SESSION_CACHE_KEY.');
    }
    if (!kv && env.SESSION_CACHE_KEY) throw new MailError('SESSION_CACHE_KEY is set but no KV backend is configured.');
    const identity = JSON.stringify([env.XJTLU_USERNAME, env.XJTLU_PASSWORD, env.XJTLU_OTP_URL, env.XJTLU_EMAIL, env.SESSION_CACHE_KEY]);
    const key = `owa_v1_${hex(await crypto.subtle.digest('SHA-256', encoder.encode(identity)))}`;
    if (cached?.key === key && cached.kv === kv && cached.until > now()) return cached.promise;
    const entry = { key, kv, until: now() + 15 * 60 * 1000 };
    cached = entry;
    entry.promise = (async () => {
      for (const [id, until] of rejected) if (until <= now()) rejected.delete(id);
      const cipher = kv && await crypto.subtle.importKey('raw', bytes(env.SESSION_CACHE_KEY), 'AES-GCM', false, ['encrypt', 'decrypt']);
      async function read(key) {
        try { return await kv.get(key); }
        catch { throw new MailError('Session KV read failed; login was not retried.'); }
      }
      const restoreStarted = Date.now();
      let record, session;
      if (kv) {
        const raw = await read(key);
        if (raw !== null && raw !== undefined) {
          try {
            if (typeof raw !== 'string' || raw.length > 256000) throw new Error();
            const [iv, ciphertext] = raw.split('.');
            if (!/^[a-f0-9]{24}$/.test(iv) || !/^[a-f0-9]+$/.test(ciphertext) || ciphertext.length % 2) throw new Error();
            record = JSON.parse(new TextDecoder().decode(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: bytes(iv), additionalData: encoder.encode(key) }, cipher, bytes(ciphertext))));
            if (record.version !== 1 || !/^[a-f0-9]{32}$/.test(record.id) || !Number.isFinite(record.expires) || record.expires > now() + MAX_AGE) throw new Error();
            session = new Session();
            session.jar = CookieJar.deserializeSync(record.jar);
          } catch { throw new MailError('Session KV record is invalid; clear this cache record or rotate SESSION_CACHE_KEY.'); }
          if (record.expires <= now() || !session.canary() || rejected.has(record.id) || await read(`${key}_revoked_${record.id}`)) session = undefined;
        }
      }
      const restoreMs = Date.now() - restoreStarted;
      const source = session ? 'kv' : 'login';
      if (!session) {
        session = await loginSession(env);
        record = { version: 1, id: hex(crypto.getRandomValues(new Uint8Array(16))), expires: now() + MAX_AGE };
      }
      entry.until = Math.min(entry.until, record.expires);
      let saved;
      let revoked = false;
      session.cacheStatus = { source, shared: !!kv, persisted: false, restoreMs };
      session.persist = async () => {
        if (!kv || revoked) return;
        const snapshot = session.jar.serializeSync();
        // Reads update tough-cookie lastAccessed; this is not a cookie rotation worth a cross-border write.
        for (const cookie of snapshot.cookies) delete cookie.lastAccessed;
        const jar = JSON.stringify(snapshot);
        if (jar === saved) return;
        try {
          const iv = crypto.getRandomValues(new Uint8Array(12));
          const ciphertext = await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: encoder.encode(key) }, cipher, encoder.encode(JSON.stringify({ ...record, jar: JSON.parse(jar) })));
          const value = `${hex(iv)}.${hex(ciphertext)}`;
          if (value.length > 256000) throw new Error('Session snapshot too large');
          await kv.put(key, value, record.expires);
          saved = jar;
          session.cacheStatus.persisted = true;
        } catch {
          // Cache failures must not turn an already completed mail write into a retryable failure.
          session.cacheStatus.persisted = false;
          console.warn('Session KV write failed; using the current in-memory session.');
        }
      };
      session.invalidate = async () => {
        revoked = true;
        rejected.set(record.id, record.expires);
        if (cached === entry) cached = undefined;
        if (kv) {
          // Per-generation markers cannot delete a newer login; KV has no atomic compare-and-delete.
          try { await kv.put(`${key}_revoked_${record.id}`, String(record.expires), record.expires); }
          catch { console.warn('Session KV revocation failed; other instances may briefly reuse the expired session.'); }
        }
      };
      if (source === 'kv') { const snapshot = session.jar.serializeSync(); for (const cookie of snapshot.cookies) delete cookie.lastAccessed; saved = JSON.stringify(snapshot); session.cacheStatus.persisted = true; }
      else await session.persist();
      return session;
    })().catch(error => { if (cached === entry) cached = undefined; throw error; });
    return entry.promise;
  };
}
export const getSession = createSessionCache();
