import { MailError, readLimited } from './auth.js';

export function cloudflareKV(env, fetcher = fetch) {
  const { CF_ACCOUNT_ID: account, CF_KV_NAMESPACE_ID: namespace, CF_KV_API_TOKEN: token } = env;
  if (!account && !namespace && !token) return undefined;
  if (!/^[a-f0-9]{32}$/i.test(account || '') || !/^[a-f0-9]{32}$/i.test(namespace || '') || !token) {
    throw new MailError('Configure CF_ACCOUNT_ID, CF_KV_NAMESPACE_ID and CF_KV_API_TOKEN.');
  }
  const base = `https://api.cloudflare.com/client/v4/accounts/${account}/storage/kv/namespaces/${namespace}/values/`;
  async function request(key, value, expires) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);
    try {
      const url = new URL(base + encodeURIComponent(key));
      if (value !== undefined) url.searchParams.set('expiration_ttl', String(Math.max(60, Math.ceil((expires - Date.now()) / 1000))));
      const response = await fetcher(url.href, { method: value === undefined ? 'GET' : 'PUT', redirect: 'error',
        headers: { Authorization: `Bearer ${token}`, ...(value === undefined ? {} : { 'Content-Type': 'application/octet-stream' }) },
        body: value, signal: controller.signal, eo: { timeoutSetting: { connectTimeout: 5000, readTimeout: 5000, writeTimeout: 5000 } } });
      const text = await readLimited(response, 256000);
      if (value === undefined && response.status === 404) {
        // Only a missing key is a cache miss; bad namespace/config must not trigger repeated SSO.
        let error; try { error = JSON.parse(text); } catch {}
        if (error?.errors?.some(e => e.code === 10009)) return null;
      }
      if (!response.ok) throw new Error();
      if (value !== undefined && JSON.parse(text).success !== true) throw new Error();
      return text;
    } catch { throw new MailError('Cloudflare KV request failed or timed out (5s).'); }
    finally { clearTimeout(timer); }
  }
  return { get: key => request(key), put: (key, value, expires) => request(key, value, expires) };
}
