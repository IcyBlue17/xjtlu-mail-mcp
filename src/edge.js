import { handleRequest } from './server.js';
export default function onRequest({ request, env }) { return handleRequest(request, env); }
