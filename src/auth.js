import { CookieJar } from 'tough-cookie';
import { parseDocument } from 'htmlparser2';
import { findOne, findAll } from 'domutils';
import { JSEncrypt } from 'jsencrypt';

export const HOME = 'https://mail.xjtlu.edu.cn/owa/';
const UIM = 'https://uim.xjtlu.edu.cn';
export const IE_UA = 'Mozilla/4.0 (compatible; MSIE 8.0; Windows NT 6.1; Trident/4.0)';
export const UIM_UA = 'Mozilla/5.0 (darwin) AppleWebKit/537.36 (KHTML, like Gecko) jsdom/30.0.1';
const HOSTS = new Set(['mail.xjtlu.edu.cn', 'uim.xjtlu.edu.cn', 'login.microsoftonline.com', 'login.windows.net']);
export class MailError extends Error {}
export function trustedUrl(value, base) {
  const url = new URL(value, base);
  if (url.protocol !== 'https:' || !HOSTS.has(url.hostname) || url.port || url.username || url.password) {
    throw new MailError('SSO returned an untrusted destination; login stopped.');
  }
  return url.href;
}
export async function readLimited(response, max = 8 * 1024 * 1024) {
  if (!response.body) return '';
  const reader = response.body.getReader();
  const chunks = []; let size = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      // EdgeOne streams can yield ArrayBuffer or string instead of Uint8Array.
      const chunk = typeof value === 'string' ? new TextEncoder().encode(value)
        : ArrayBuffer.isView(value) ? new Uint8Array(value.buffer, value.byteOffset, value.byteLength) : new Uint8Array(value);
      size += chunk.byteLength;
      if (size > max) throw new MailError('Upstream response exceeds size limit.');
      chunks.push(chunk);
    }
  } finally { await reader.cancel(); }
  const buffer = new Uint8Array(size); let offset = 0;
  for (const chunk of chunks) { buffer.set(chunk, offset); offset += chunk.length; }
  return new TextDecoder().decode(buffer);
}
export class Session {
  constructor(fetcher = fetch) {
    this.jar = new CookieJar();
    // Call fetch unbound: Cloudflare Workers throws "Illegal invocation" when fetch runs as a method of this object.
    this.fetcher = (url, init) => fetcher(url, init);
  }
  async request(value, { method = 'GET', body, headers = {}, follow = true, ua = IE_UA } = {}) {
    let url = trustedUrl(value);
    for (let i = 0; i < 15; i++) {
      const response = await this.fetcher(url, {
        method, body, redirect: 'manual',
        ...(typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function' ? { signal: AbortSignal.timeout(25000) } : {}),
        eo: { timeoutSetting: { connectTimeout: 25000, readTimeout: 25000, writeTimeout: 25000 } },
        headers: { 'User-Agent': ua, 'Accept': '*/*', 'Accept-Encoding': 'identity', ...headers, Cookie: this.jar.getCookieStringSync(url) },
      });
      const cookies = response.headers.getSetCookie?.() ?? splitCookies(response.headers.get('set-cookie') || '');
      for (const cookie of cookies) this.jar.setCookieSync(cookie, url);
      const location = response.headers.get('location');
      if (follow && location && [301, 302, 303, 307, 308].includes(response.status)) {
        await response.body?.cancel();
        url = trustedUrl(location, url);
        if (response.status === 303 || ([301, 302].includes(response.status) && method === 'POST')) {
          method = 'GET'; body = undefined; headers = {};
        }
        continue;
      }
      const text = await readLimited(response);
      if (response.status === 412 || /\$_(?:ss|ts)\s*[=\.]/.test(text.slice(0, 1000))) {
        throw new MailError('UIM WAF challenge: darwin UA was not accepted by this network.');
      }
      return { status: response.status, headers: response.headers, text, url };
    }
    throw new MailError('Too many SSO redirects.');
  }
  canary() { return this.jar.getCookiesSync(HOME).find(c => c.key === 'X-OWA-CANARY')?.value; }
}
export function splitCookies(header) { return header.split(/,(?=\s*[^;,=\s]+\s*=)/).filter(Boolean); }
export function formFrom(html, current) {
  const doc = parseDocument(html);
  const form = findOne(n => n.name === 'form', doc.children, true);
  if (form) {
    const data = Object.fromEntries(findAll(n => n.name === 'input' && n.attribs.name, form.children)
      .map(n => [n.attribs.name, n.attribs.value || '']));
    return { action: trustedUrl(form.attribs.action || current, current), data };
  }
  const match = html.match(/\$Config\s*=\s*(\{.*?\});/s);
  if (!match) return null;
  let c; try { c = JSON.parse(match[1]); } catch { return null; }
  if (!c.urlPost) return null;
  const data = { ...c.oPostParams, LoginOptions: '3' };
  if (c.sFTName && c.sFT) data[c.sFTName] = c.sFT;
  if (c.sCtx) data.ctx = c.sCtx;
  if (c.canary) data[c.sCanaryTokenName || 'canary'] = c.canary;
  if (c.sessionId) data.hpgrequestid = c.sessionId;
  return { action: trustedUrl(c.urlPost, current), data };
}
export async function totp(uri, now = Date.now()) {
  const url = new URL(uri);
  const secret = (url.searchParams.get('secret') || '').toUpperCase().replace(/=+$/, '');
  const algorithm = (url.searchParams.get('algorithm') || 'SHA1').toUpperCase();
  const digits = Number(url.searchParams.get('digits') || 6);
  const period = Number(url.searchParams.get('period') || 30);
  if (url.protocol !== 'otpauth:' || url.hostname !== 'totp' || !/^[A-Z2-7]+$/.test(secret) ||
      !['SHA1', 'SHA256', 'SHA512'].includes(algorithm) || ![6, 8].includes(digits) || !Number.isInteger(period) || period < 1) {
    throw new MailError('Invalid XJTLU_OTP_URL.');
  }
  let bits = 0, value = 0; const bytes = [];
  for (const c of secret) {
    value = (value << 5) | 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(c); bits += 5;
    if (bits >= 8) { bits -= 8; bytes.push((value >>> bits) & 255); }
  }
  const counter = new Uint8Array(8);
  new DataView(counter.buffer).setBigUint64(0, BigInt(Math.floor(now / 1000 / period)));
  const key = await crypto.subtle.importKey('raw', new Uint8Array(bytes), { name: 'HMAC', hash: algorithm.replace('SHA', 'SHA-') }, false, ['sign']);
  const hash = new Uint8Array(await crypto.subtle.sign('HMAC', key, counter));
  const offset = hash.at(-1) & 15;
  const number = new DataView(hash.buffer).getUint32(offset) & 0x7fffffff;
  return String(number % 10 ** digits).padStart(digits, '0');
}
export function encryptPassword(password, publicKey) {
  const rsa = new JSEncrypt();
  rsa.setPublicKey(`-----BEGIN PUBLIC KEY-----\n${publicKey}\n-----END PUBLIC KEY-----`);
  const encrypted = rsa.encrypt(password);
  if (!encrypted) throw new MailError('UIM password encryption failed.');
  return encrypted;
}
function json(result, stage) {
  if (result.status !== 200) throw new MailError(`${stage}: HTTP ${result.status}.`);
  try { return JSON.parse(result.text); } catch { throw new MailError(`${stage}: expected JSON response.`); }
}
async function postForm(session, form, ua) {
  return session.request(form.action, { method: 'POST', body: new URLSearchParams(form.data).toString(),
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, ua });
}
export async function login(env, fetcher = fetch) {
  for (const key of ['XJTLU_USERNAME', 'XJTLU_PASSWORD', 'XJTLU_OTP_URL']) {
    if (!env[key]) throw new MailError(`Missing ${key}.`);
  }
  const session = new Session(fetcher);
  const initial = await session.request(HOME, { follow: false });
  const location = initial.headers.get('location');
  if (!location) throw new MailError('OWA did not return the Microsoft SSO redirect.');
  const microsoft = new URL(trustedUrl(location, HOME));
  microsoft.searchParams.set('login_hint', env.XJTLU_EMAIL || `${env.XJTLU_USERNAME}@student.xjtlu.edu.cn`);
  const saml = await session.request(microsoft.href);
  const idp = formFrom(saml.text, saml.url);
  if (!idp?.data.SAMLRequest || new URL(idp.action).hostname !== 'uim.xjtlu.edu.cn') throw new MailError(`Missing school SAMLRequest form (HTTP ${saml.status}; host ${new URL(saml.url).hostname}; bytes ${saml.text.length}; fields ${Object.keys(idp?.data || {}).filter(k => /^[A-Za-z0-9_]{1,40}$/.test(k)).join(',')}; ${saml.text.match(/AADSTS[0-9]+/)?.[0] || 'no AADSTS code'}).`);
  await session.request(`${UIM}/`, { follow: false, ua: UIM_UA });
  const policy = json(await session.request(`${UIM}/esc-sso/api/v3/auth/policy`, { ua: UIM_UA }), 'UIM policy');
  const { publicKey, publicKeyId } = policy.data?.param || {};
  if (!publicKey || !publicKeyId) throw new MailError('UIM policy is missing its public key.');
  const authenticate = async payload => json(await session.request(`${UIM}/esc-sso/api/v3/auth/doLogin`, {
    method: 'POST', ua: UIM_UA, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  }), 'UIM login');
  let result = await authenticate({ authType: 'webLocalAuth', dataField: {
    username: env.XJTLU_USERNAME, password: encryptPassword(env.XJTLU_PASSWORD, publicKey), publicKeyId,
  } });
  const passwordCode = String(result.code).replace(/[^A-Za-z0-9_-]/g, '').slice(0, 40);
  if (String(result.code) !== '0' || String(result.data?.redirect || result.data).includes('mfaLogin')) {
    result = await authenticate({ authType: 'webOtpAuth', dataField: {
      username: env.XJTLU_USERNAME, password: '', otp: await totp(env.XJTLU_OTP_URL),
    }, redirectUri: '' });
  }
  if (String(result.code) !== '0') throw new MailError(`UIM rejected login (password code ${passwordCode}; final code ${String(result.code).replace(/[^A-Za-z0-9_-]/g, '').slice(0, 40)}); check credentials and OTP.`);
  let response = await postForm(session, idp, UIM_UA);
  const assertion = formFrom(response.text, response.url);
  if (!assertion?.data.SAMLResponse) throw new MailError('IdP did not return SAMLResponse.');
  response = await postForm(session, assertion, IE_UA);
  for (let i = 0; i < 12 && !session.canary(); i++) {
    const form = formFrom(response.text, response.url);
    if (!form) break;
    response = await postForm(session, form, IE_UA);
  }
  if (!session.canary()) throw new MailError('SSO did not return X-OWA-CANARY.');
  return session;
}
