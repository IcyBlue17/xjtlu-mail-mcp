import { handleRequest } from '../src/server.js';

const TOKEN_PATH = /^\/mcp\/([A-Za-z0-9_-]{32,256})$/;

// The session cache passes an absolute expiry in ms; Workers KV takes a relative TTL of at least 60 seconds.
// One wrapper per binding: the cache compares the KV object by identity to reuse its in-memory session.
let wrappedBinding, wrapper;
function sessionKV(binding) {
  if (binding !== wrappedBinding) {
    wrappedBinding = binding;
    wrapper = {
      get: key => binding.get(key),
      put: (key, value, expiresMs) => binding.put(key, value, { expirationTtl: Math.max(60, Math.ceil((expiresMs - Date.now()) / 1000)) }),
    };
  }
  return wrapper;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const token = url.pathname.match(TOKEN_PATH)?.[1];
    if (token) {
      // For clients that can only store a URL: move the path token into the bearer header.
      url.pathname = '/mcp';
      const headers = new Headers(request.headers);
      headers.set('Authorization', `Bearer ${token}`);
      request = new Request(url, new Request(request, { headers }));
    } else if (url.pathname !== '/mcp') {
      return new Response('Not found', { status: 404, headers: { 'Cache-Control': 'no-store' } });
    }
    const { SESSION_KV: binding, ...rest } = env;
    return handleRequest(request, binding && rest.SESSION_CACHE_KEY ? { ...rest, XJTLU_SESSION_KV: sessionKV(binding) } : rest);
  },
};
