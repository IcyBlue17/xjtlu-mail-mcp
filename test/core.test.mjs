import { test } from 'node:test';
import assert from 'node:assert/strict';
import { generateKeyPairSync, privateDecrypt, constants } from 'node:crypto';
import { bundle } from '../scripts/build.mjs';
await bundle('src/auth.js', '.local-build/test-auth.mjs');
await bundle('src/server.js', '.local-build/test-server.mjs');
const { totp, formFrom, trustedUrl, splitCookies, Session, encryptPassword, login, UIM_UA, readLimited } = await import('../.local-build/test-auth.mjs');
const { handleRequest } = await import('../.local-build/test-server.mjs');
await bundle('src/mail.js', '.local-build/test-mail.mjs');
const { MailClient, restriction } = await import('../.local-build/test-mail.mjs');
const env = { MCP_AUTH_TOKEN: 'a'.repeat(40) };
test('EdgeOne response chunks preserve strings, ArrayBuffers and sliced views with byte limits', async () => {
  const response = () => ({ body: new ReadableStream({ start(c) {
    c.enqueue('西浦');
    c.enqueue(new TextEncoder().encode('mail').buffer);
    c.enqueue(new Uint8Array([0, 33, 0]).subarray(1, 2));
    c.close();
  } }) });
  assert.equal(await readLimited(response(), 11), '西浦mail!');
  await assert.rejects(readLimited(response(), 10), /size limit/);
});
const rpc = async (method, params, client, options = {}) => {
  const req = new Request('https://mcp.example/mcp', { method: 'POST', headers: {
    'Content-Type': 'application/json', Accept: 'application/json, text/event-stream', Authorization: `Bearer ${env.MCP_AUTH_TOKEN}`, ...options.headers,
  }, body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }) });
  return handleRequest(req, env, async () => client);
};
const response = (...items) => ({ status: 200, text: JSON.stringify({ Body: { ResponseMessages: { Items: items } } }) });
const ok = extra => ({ ResponseCode: 'NoError', ...extra });
function fakeMail(messages) {
  const calls = [];
  const client = new MailClient({ canary: () => 'secret', request: async (url, req) => {
    calls.push({ url, ...JSON.parse(req.body) }); return messages.shift();
  } });
  return { client, calls };
}
test('RFC 6238 TOTP vector', async () => {
  assert.equal(await totp('otpauth://totp?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&digits=8', 59000), '94287082');
  await assert.rejects(totp('https://evil.test/?secret=ABC'));
});
test('RSA uses randomized PKCS1 v1.5 and preserves Unicode', () => {
  const { publicKey, privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048 });
  const pem = publicKey.export({ type: 'spki', format: 'pem' }).replace(/-----[^\n]+-----|\s/g, '');
  const a = encryptPassword('密码123', pem), b = encryptPassword('密码123', pem);
  assert.notEqual(a, b);
  const block = privateDecrypt({ key: privateKey, padding: constants.RSA_NO_PADDING }, Buffer.from(a, 'base64'));
  assert.equal(block[0], 0); assert.equal(block[1], 2);
  const end = block.indexOf(0, 2); assert.ok(end >= 10);
  assert.equal(block.subarray(end + 1).toString(), '密码123');
});
test('SSO parses entities, hidden inputs and Microsoft config', () => {
  assert.deepEqual(formFrom('<form action="/sso?a=1&amp;b=2"><input name="SAMLResponse" value="a&amp;b"></form>', 'https://uim.xjtlu.edu.cn/').data, { SAMLResponse: 'a&b' });
  assert.equal(formFrom('$Config={"urlPost":"/kmsi","sFTName":"flowToken","sFT":"token"};', 'https://login.microsoftonline.com/').data.flowToken, 'token');
  assert.throws(() => trustedUrl('https://mail.xjtlu.edu.cn.evil.com/'));
  assert.throws(() => formFrom('<form action="http://uim.xjtlu.edu.cn/"></form>', 'https://uim.xjtlu.edu.cn/'));
});
test('cookie jar keeps host boundaries and handles Expires commas', async () => {
  assert.equal(splitCookies('a=1; Expires=Wed, 21 Oct 2030 07:28:00 GMT, b=2; Path=/').length, 2);
  const calls = [];
  const session = new Session(async (url, req) => {
    calls.push(req.headers.Cookie);
    return calls.length === 1 ? new Response(null, { status: 302, headers: { Location: 'https://login.microsoftonline.com/', 'Set-Cookie': 'secret=123; Path=/; Secure' } }) : new Response('ok');
  });
  await session.request('https://mail.xjtlu.edu.cn/owa/');
  assert.equal(calls[1], '');
});
test('pure HTTP login follows UIM UA, OTP, SAML and KMSI', async () => {
  const { publicKey } = generateKeyPairSync('rsa', { modulusLength: 2048 });
  const pem = publicKey.export({ type: 'spki', format: 'pem' }).replace(/-----[^\n]+-----|\s/g, '');
  let step = 0;
  const fetcher = async (url, req) => {
    step++;
    if (step === 1) return new Response(null, { status: 302, headers: { Location: 'https://login.microsoftonline.com/auth' } });
    if (step === 2) return new Response('<form action="https://uim.xjtlu.edu.cn/idp"><input name="SAMLRequest" value="request"></form>');
    if (step >= 3 && step <= 7) assert.equal(req.headers['User-Agent'], UIM_UA);
    if (step === 3) return new Response('uim');
    if (step === 4) return Response.json({ data: { param: { publicKey: pem, publicKeyId: '1' } } });
    if (step === 5) { assert.equal(JSON.parse(req.body).authType, 'webLocalAuth'); return Response.json({ code: 0, data: { redirect: 'mfaLogin' } }); }
    if (step === 6) { assert.match(JSON.parse(req.body).dataField.otp, /^\d{6}$/); return Response.json({ code: 0 }); }
    if (step === 7) return new Response('<form action="https://login.microsoftonline.com/sso"><input name="SAMLResponse" value="response"></form>');
    if (step === 8) return new Response('$Config={"urlPost":"https://mail.xjtlu.edu.cn/owa/","sFT":"flow","sFTName":"flowToken"};');
    return new Response('mail', { headers: { 'Set-Cookie': 'X-OWA-CANARY=canary; Path=/; Secure' } });
  };
  const s = await login({ XJTLU_USERNAME: 'test', XJTLU_PASSWORD: 'test', XJTLU_OTP_URL: 'otpauth://totp?secret=JBSWY3DPEHPK3PXP' }, fetcher);
  assert.equal(s.canary(), 'canary'); assert.equal(step, 9);
});
test('MCP auth and origin checks precede mailbox calls', async () => {
  assert.equal((await rpc('tools/list', {}, null, { headers: { Authorization: 'wrong' } })).status, 401);
  assert.equal((await rpc('tools/list', {}, null, { headers: { Origin: 'https://evil.test' } })).status, 403);
  const r = await handleRequest(new Request('https://mcp.example/mcp'), {});
  assert.equal(r.status, 503);
});
test('MCP initialize and tool discovery work with official transport', async () => {
  const r = await rpc('initialize', { protocolVersion: '2025-03-26', capabilities: {}, clientInfo: { name: 'test', version: '1' } });
  assert.equal(r.status, 200); assert.equal((await r.json()).result.serverInfo.name, 'xjtlu-mail-mcp');
  const tools = (await (await rpc('tools/list', {})).json()).result.tools;
  assert.equal(tools.length, 17);
  assert.equal(tools.find(t => t.name === 'send_email').annotations.readOnlyHint, false);
});
test('stateless transport rejects stream and session methods without opening a stream', async () => {
  for (const method of ['GET', 'HEAD', 'DELETE']) {
    const r = await handleRequest(new Request('https://mcp.example/mcp', { method, headers: { Authorization: `Bearer ${env.MCP_AUTH_TOKEN}` } }), env);
    assert.equal(r.status, 405);
    assert.equal(r.headers.get('Allow'), 'POST, OPTIONS');
    assert.equal(await r.text(), '');
  }
});
test('writes require confirmation and reject unknown or malformed inputs', async () => {
  let called = false;
  const c = { send: () => { called = true; } };
  const r = await rpc('tools/call', { name: 'send_email', arguments: { to: ['valid@example.com'], subject: 'hi', body: 'test' } }, c);
  assert.equal((await r.json()).result.isError, true); assert.equal(called, false);
  const search = await rpc('tools/call', { name: 'search_messages', arguments: { limit: -1 } }, c);
  assert.equal((await search.json()).result.isError, true);
});
test('title pagination returns next offset and final page', async () => {
  const { client, calls } = fakeMail([response(ok({ RootFolder: { Items: [{ ItemId: { Id: '1' }, Subject: 'Hi' }], TotalItemsInView: 2, IncludesLastItemInRange: false, IndexedPagingOffset: 1 } })), response(ok({ RootFolder: { Items: [], TotalItemsInView: 2, IncludesLastItemInRange: true } }))]);
  const a = { folder: 'inbox', offset: 0, limit: 1 };
  const first = await client.list(a, true); assert.equal(first.next_offset, 1); assert.equal(first.has_more, true);
  assert.equal(first.items[0].subject, 'Hi'); assert.equal(calls[0].Body.ItemShape.AdditionalProperties.length, 2);
  assert.equal((await client.list({ ...a, offset: 2 })).has_more, false);
});
test('search combines false boolean filters and timezone dates', () => {
  const r = restriction({ is_read: false, has_attachments: false, since: '2026-10-14T10:00:00+08:00', subject: 'test' });
  assert.equal(r.Item.Items.length, 4);
  assert.equal(r.Item.Items[1].FieldURIOrConstant.Item.Value, '2026-10-14T02:00:00.000Z');
});
test('partial upstream failures never become empty mailbox or success', async () => {
  const { client } = fakeMail([response(ok({}), { ResponseCode: 'ErrorAccessDenied', MessageText: 'private secret' })]);
  await assert.rejects(client.remove({ item_ids: ['1', '2'] }), e => e.message.includes('partially') && !e.message.includes('private secret'));
});
test('send and draft keep text newlines and attachment bytes', async () => {
  const { client, calls } = fakeMail([response(ok({})), response(ok({ Items: [{ ItemId: { Id: 'draft' } }] }))]);
  const a = { to: ['a@example.com'], cc: [], bcc: [], subject: 'Hi', body: 'one\ntwo', body_type: 'Text', attachments: [{ name: 'a.txt', content_type: 'text/plain', content_base64: 'aGk=' }] };
  await client.send(a); await client.send(a, true);
  assert.equal(calls[0].Body.Items[0].Body.Value, 'one\ntwo'); assert.equal(calls[0].Body.MessageDisposition, 'SendAndSaveCopy');
  assert.equal(calls[1].Body.MessageDisposition, 'SaveOnly'); assert.equal(calls[1].Body.SavedItemFolderId.Id, 'drafts');
});
test('reply and updates retrieve current ChangeKey before writing', async () => {
  const item = { ItemId: { Id: '1', ChangeKey: 'latest' } };
  const { client, calls } = fakeMail([response(ok({ Items: [item] })), response(ok({})), response(ok({ Items: [item] })), response(ok({}))]);
  await client.reference({ item_id: '1', body: 'hi', reply_all: true });
  await client.update({ item_ids: ['1'] }, 'IsRead', true);
  assert.equal(calls[1].Body.Items[0].ReferenceItemId.ChangeKey, 'latest');
  assert.equal(calls[1].Body.Items[0].__type, 'ReplyAllToItem:#Exchange');
  assert.equal(calls[3].Body.ItemChanges[0].ItemId.ChangeKey, 'latest');
});
test('deleted-folder moves use recoverable DeleteItem', async () => {
  const { client, calls } = fakeMail([response(ok({}))]);
  await client.move({ item_ids: ['1'], to_folder: 'deleted' });
  assert.equal(calls[0].Body.DeleteType, 'MoveToDeletedItems');
});
test('MCP send defaults and explicit empty cc/bcc are valid', async () => {
  let sent;
  const r = await rpc('tools/call', { name: 'send_email', arguments: { to: ['valid@example.com'], cc: [], bcc: [], subject: 'hi', body: 'line1\nline2', confirm: true } }, { send: a => { sent = a; return { ok: true }; } });
  assert.equal((await r.json()).result.isError, undefined);
  assert.equal(sent.body_type, 'Text'); assert.deepEqual(sent.attachments, []);
});
test('upstream response limits and WAF errors fail explicitly', async () => {
  const { readLimited } = await import('../.local-build/test-auth.mjs');
  await assert.rejects(readLimited(new Response('123456'), 5), /size limit/);
  const s = new Session(async () => new Response('challenge', { status: 412 }));
  await assert.rejects(s.request('https://uim.xjtlu.edu.cn/'), /WAF/);
});
test('EdgeOne fetch works without AbortSignal.timeout and uses native timeouts', async () => {
  const original = globalThis.AbortSignal;
  let options;
  const reply = new Response('ok');
  try {
    globalThis.AbortSignal = undefined;
    const s = new Session(async (_url, init) => { options = init; return reply; });
    assert.equal((await s.request('https://uim.xjtlu.edu.cn/')).status, 200);
    assert.equal(options.signal, undefined);
    assert.equal(options.eo.timeoutSetting.readTimeout, 25000);
  } finally { globalThis.AbortSignal = original; }
});
test('Session calls fetch without binding it to the session (Cloudflare Workers Illegal invocation)', async () => {
  // Workers' fetch throws when invoked with a `this` other than undefined or globalThis.
  function workersFetch() {
    if (this !== undefined && this !== globalThis) throw new TypeError('Illegal invocation');
    return new Response('ok');
  }
  assert.equal((await new Session(workersFetch).request('https://uim.xjtlu.edu.cn/')).status, 200);
});
