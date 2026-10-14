import { HOME, login, MailError } from './auth.js';
const type = name => `${name}:#Exchange`;
// Avoid the older EdgeOne CLI mistaking this EWS type for an HTTP handler name.
const requestHeaderType = ['Json', 'RequestHeaders'].join('');
export const prop = FieldURI => ({ __type: type('PropertyUri'), FieldURI });
const itemId = Id => ({ __type: type('ItemId'), Id });
const folders = { inbox: 'inbox', sent: 'sentitems', sentitems: 'sentitems', drafts: 'drafts', deleted: 'deleteditems', deleteditems: 'deleteditems', junk: 'junkemail', junkemail: 'junkemail', archive: 'archive', root: 'msgfolderroot' };
export const folderId = folder => folders[folder]
  ? { __type: type('DistinguishedFolderId'), Id: folders[folder] }
  : { __type: type('FolderId'), Id: folder };
const fields = ['Subject', 'DateTimeReceived', 'From', 'IsRead', 'HasAttachments', 'Importance', 'Preview', 'Size', 'ConversationId'];
export function restriction(a) {
  const parts = [];
  for (const [key, field] of Object.entries({ sender: 'From', recipient: 'DisplayTo', subject: 'Subject', body: 'Body' })) {
    if (a[key]) parts.push({ __type: type('Contains'), ContainmentMode: 'Substring', ContainmentComparison: 'IgnoreCase', Item: prop(field), Constant: { Value: a[key] } });
  }
  for (const [key, field, op] of [['since', 'DateTimeReceived', 'IsGreaterThanOrEqualTo'], ['until', 'DateTimeReceived', 'IsLessThan'], ['is_read', 'IsRead', 'IsEqualTo'], ['has_attachments', 'HasAttachments', 'IsEqualTo'], ['importance', 'Importance', 'IsEqualTo']]) {
    if (a[key] !== undefined) parts.push({ __type: type(op), Item: prop(field), FieldURIOrConstant: { Item: {
      __type: type('Constant'), Value: key === 'since' || key === 'until' ? new Date(a[key]).toISOString() : String(a[key]),
    } } });
  }
  return parts.length ? { Item: parts.length === 1 ? parts[0] : { __type: type('And'), Items: parts } } : undefined;
}
export function summary(item) {
  const from = item.From?.Mailbox || item.From || {};
  return { item_id: item.ItemId?.Id, change_key: item.ItemId?.ChangeKey, subject: item.Subject || '(无主题)',
    sender: from.Name || '', sender_email: from.EmailAddress || '', received: item.DateTimeReceived,
    is_read: item.IsRead, has_attachments: item.HasAttachments, importance: item.Importance,
    preview: item.Preview || '', size: item.Size, conversation_id: item.ConversationId?.Id };
}
const address = EmailAddress => ({ __type: type('EmailAddress'), RoutingType: 'SMTP', EmailAddress, Name: EmailAddress });
const content = a => ({ __type: type('BodyContentType'), BodyType: a.body_type || 'Text', Value: a.body || '' });
function page(root, offset, count) {
  const last = root.IncludesLastItemInRange === true || root.IncludesLastItemInRange === 'true';
  const next = Number(root.IndexedPagingOffset);
  const total = Number.isFinite(Number(root.TotalItemsInView)) ? Number(root.TotalItemsInView) : null;
  return { total, has_more: !last && count > 0 && (total === null || offset + count < total),
    next_offset: last || !count || (total !== null && offset + count >= total) ? null : (next > offset ? next : offset + count) };
}
export class MailClient {
  constructor(session) { this.session = session; }
  async call(action, body) {
    const response = await this.session.request(`${HOME}service.svc?action=${action}&app=Mail`, {
      method: 'POST', follow: false,
      headers: { 'Content-Type': 'application/json; charset=utf-8', Action: action, 'X-Requested-With': 'XMLHttpRequest', 'X-OWA-CANARY': this.session.canary() },
      body: JSON.stringify({ __type: type(`${action}JsonRequest`), Header: { __type: type(requestHeaderType), RequestServerVersion: 'Exchange2013',
        TimeZoneContext: { __type: type('TimeZoneContext'), TimeZoneDefinition: { __type: type('TimeZoneDefinitionType'), Id: 'China Standard Time' } } },
      Body: { __type: type(`${action}Request`), ...body } }),
    });
    if ([301, 302, 401, 403, 440].includes(response.status)) throw new MailError('OWA_SESSION_EXPIRED');
    if (response.status !== 200) throw new MailError(`OWA ${action}: HTTP ${response.status}; write outcome may be unknown. Do not blindly retry writes.`);
    let data; try { data = JSON.parse(response.text); } catch { throw new MailError('OWA returned a non-JSON response.'); }
    const messages = data.Body?.ResponseMessages?.Items;
    if (!Array.isArray(messages) || !messages.length) throw new MailError(`OWA ${action}: malformed response.`);
    const failures = messages.map((m, index) => ({ index, code: m.ResponseCode })).filter(m => m.code !== 'NoError');
    if (failures.length) {
      // Report all failed indexes; a batch can have already changed some items.
      throw new MailError(`OWA ${action}: ${JSON.stringify(failures.map(f => ({ index: f.index, code: /^Error[A-Za-z0-9]+$/.test(f.code) ? f.code : 'UnknownError' })))}. Batch may be partially applied.`);
    }
    return messages;
  }
  async list(a, titles = false) {
    const [response] = await this.call('FindItem', { ItemShape: { __type: type('ItemResponseShape'), BaseShape: 'IdOnly', AdditionalProperties: (titles ? ['Subject', 'DateTimeReceived'] : fields).map(prop) },
      ParentFolderIds: [folderId(a.folder)], Traversal: 'Shallow',
      Paging: { __type: type('IndexedPageView'), BasePoint: 'Beginning', Offset: a.offset, MaxEntriesReturned: a.limit },
      ViewFilter: 'All', ClutterFilter: 'All', SortOrder: [{ __type: type('SortResults'), Order: a.ascending ? 'Ascending' : 'Descending', Path: prop('DateTimeReceived') }],
      Restriction: restriction(a),
    });
    const root = response.RootFolder;
    if (!root) throw new MailError('OWA FindItem: missing RootFolder.');
    const items = root.Items || [];
    return { folder: a.folder, ...page(root, a.offset, items.length), items: items.map(i => titles ? { item_id: i.ItemId?.Id, subject: i.Subject || '(无主题)', received: i.DateTimeReceived } : summary(i)) };
  }
  async get(id, bodyType = 'Text') {
    const [response] = await this.call('GetItem', { ItemShape: { __type: type('ItemResponseShape'), BaseShape: 'AllProperties', BodyType: bodyType,
      FilterHtmlContent: true, AddBlankTargetToLinks: true, MaximumBodySize: 1048576, AdditionalProperties: [prop('Attachments')] }, ItemIds: [itemId(id)] });
    const item = response.Items?.[0];
    if (!item) throw new MailError('OWA GetItem: missing message.');
    return item;
  }
  async read(a) {
    const i = await this.get(a.item_id, a.body_type);
    const body = i.Body || i.NormalizedBody || {};
    return { ...summary(i), body: body.Value || '', body_type: body.BodyType || a.body_type, body_truncated: body.IsTruncated === true,
      to: i.ToRecipients || [], cc: i.CcRecipients || [], attachments: (i.Attachments || []).map(x => ({ attachment_id: x.AttachmentId?.Id, name: x.Name, content_type: x.ContentType, size: x.Size, is_inline: x.IsInline })) };
  }
  async listFolders(a) {
    const [r] = await this.call('FindFolder', { Traversal: 'Deep', FolderShape: { __type: type('FolderResponseShape'), BaseShape: 'Default', AdditionalProperties: ['DisplayName', 'TotalCount', 'UnreadCount', 'ChildFolderCount'].map(prop) },
      ParentFolderIds: [folderId('root')], Paging: { __type: type('IndexedPageView'), BasePoint: 'Beginning', Offset: a.offset, MaxEntriesReturned: a.limit } });
    if (!r.RootFolder) throw new MailError('OWA FindFolder: missing RootFolder.');
    const items = r.RootFolder.Folders || [];
    return { ...page(r.RootFolder, a.offset, items.length), folders: items };
  }
  async stats(a) {
    const [r] = await this.call('GetFolder', { FolderShape: { __type: type('FolderResponseShape'), BaseShape: 'Default', AdditionalProperties: ['TotalCount', 'UnreadCount', 'ChildFolderCount'].map(prop) }, FolderIds: [folderId(a.folder)] });
    if (!r.Folders?.length) throw new MailError('OWA GetFolder: missing folder.');
    return { folders: r.Folders };
  }
  async attachment(a) {
    const [r] = await this.call('GetAttachment', { AttachmentIds: [{ __type: type('AttachmentId'), Id: a.attachment_id }] });
    const attachment = r.Attachments?.[0];
    if (!attachment || typeof attachment.Content !== 'string') throw new MailError('No file content returned for attachment.');
    if (attachment.Content.length > 2800000) throw new MailError('Attachment exceeds 2 MiB MCP download limit; use OWA for this attachment.');
    return { name: attachment.Name, content_type: attachment.ContentType, content_base64: attachment.Content };
  }
  async send(a, draft = false) {
    const item = { __type: type('Message'), Subject: a.subject, Body: content(a), ToRecipients: a.to.map(address),
      CcRecipients: a.cc.map(address), BccRecipients: a.bcc.map(address), Attachments: a.attachments.map(x => ({ __type: type('FileAttachment'), Name: x.name, ContentType: x.content_type, Content: x.content_base64 })) };
    return { responses: await this.call('CreateItem', { Items: [item], MessageDisposition: draft ? 'SaveOnly' : 'SendAndSaveCopy',
      ...(draft ? { SavedItemFolderId: folderId('drafts') } : {}) }) };
  }
  async reference(a, forward = false) {
    const original = await this.get(a.item_id);
    if (!original.ItemId?.ChangeKey) throw new MailError('Missing ChangeKey; write stopped.');
    const item = { __type: type(forward ? 'ForwardItem' : a.reply_all ? 'ReplyAllToItem' : 'ReplyToItem'), ReferenceItemId: { __type: type('ItemId'), ...original.ItemId }, NewBodyContent: content(a) };
    if (forward) item.ToRecipients = a.to.map(address);
    return { responses: await this.call('CreateItem', { Items: [item], MessageDisposition: 'SendAndSaveCopy' }) };
  }
  async update(a, field, value) {
    const ids = [];
    for (const id of a.item_ids) {
      const item = await this.get(id);
      if (!item.ItemId?.ChangeKey) throw new MailError('Missing ChangeKey; write stopped.');
      ids.push({ __type: type('ItemId'), ...item.ItemId });
    }
    return { responses: await this.call('UpdateItem', { ConflictResolution: 'AutoResolve', MessageDisposition: 'SaveOnly', ItemChanges: ids.map(id => ({
      __type: type('ItemChange'), ItemId: id, Updates: [{ __type: type('SetItemField'), Path: prop(field), Item: { __type: type('Message'), [field]: value } }],
    })) }) };
  }
  async remove(a) { return { responses: await this.call('DeleteItem', { DeleteType: 'MoveToDeletedItems', ItemIds: a.item_ids.map(itemId) }) }; }
  async move(a) {
    if (['deleted', 'deleteditems'].includes(a.to_folder)) return this.remove(a);
    // shortcut: this OWA instance may reject generic MoveItem; surface the failure rather than copy/delete.
    return { responses: await this.call('MoveItem', { ToFolderId: folderId(a.to_folder), ItemIds: a.item_ids.map(itemId) }) };
  }
}

// shortcut: per-isolate memory cache only; add encrypted shared storage if cold-start login volume becomes a problem.
let cached;
export async function getClient(env) {
  const key = JSON.stringify([env.XJTLU_USERNAME, env.XJTLU_PASSWORD, env.XJTLU_OTP_URL, env.XJTLU_EMAIL]);
  if (!cached || cached.key !== key || cached.expires < Date.now()) {
    const entry = { key, expires: Date.now() + 15 * 60 * 1000 };
    entry.promise = login(env).then(session => new MailClient(session)).catch(error => { if (cached === entry) cached = undefined; throw error; });
    cached = entry;
  }
  return cached.promise;
}
export function invalidateClient() { cached = undefined; }
