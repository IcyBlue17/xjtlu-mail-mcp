import { handleRequest } from './server.js';
export default function onRequest({ request, env }) { return handleRequest(request, { ...env, XJTLU_SESSION_KV: typeof XJTLU_SESSION_KV !== 'undefined' ? XJTLU_SESSION_KV : env.XJTLU_SESSION_KV }); }
