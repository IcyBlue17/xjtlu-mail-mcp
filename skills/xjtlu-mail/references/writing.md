# 草稿、发信与邮件管理

## 先判断用户授权范围

“帮我写一封回复”通常是生成文字，不自动发送，也不一定意味着保存到邮箱草稿。可在聊天中提供草稿；用户要求“保存到草稿箱”才调用 create_draft。明确要求发送且对象和内容明确时可直接执行，不机械追加确认。

发送、回复、转发、移动、删除要求参数 `confirm:true`。这个字段不会弹出确认框，不代替授权判断。标已读、分类和旗标虽然没有 confirm 字段，也只能在用户请求范围内变更。

示例中的地址和 ID 全是占位示意；绝不能为了验证 Skill 实际发一封测试信。

## 1. 新邮件与草稿

`create_draft` 和 `send_email` 共用以下字段：

| 字段 | 规则 |
|---|---|
| to | 必填，1–50 个有效邮箱地址；不能放姓名或多个地址拼成的单个字符串 |
| cc / bcc | 可选地址数组，默认 []，各最多 50 个 |
| subject | 必填字符串，最长 998 字符 |
| body | 必填字符串，最长 500000 字符 |
| body_type | Text 或 HTML，默认 Text |
| attachments | 默认 []，最多 10 项；每项 name 必填（1–255 字符），content_base64 必填，content_type 默认 application/octet-stream |
| confirm | 仅 send_email 必须为 true；create_draft 不接受此字段 |

```json
{"tool":"create_draft","arguments":{"to":["teacher@example.com"],"subject":"课程问题","body":"老师您好：\n\n我想咨询……\n\n谢谢！","body_type":"Text"}}
```

确认用户要求发送时改用 send_email，添加 `"confirm":true`。默认纯文本保留换行；HTML 只在用户需要格式时使用。不要把字面量 `\\n` 当真正换行。

附件必须是实际文件内容的 base64，不能填本地路径、文件 URL、伪造内容或 data: 前缀。单个字段允许最多 2800000 个 base64 字符，但 EdgeOne 整个请求约 1 MiB，实际上传限制更小；base64 还会膨胀约三分之一。预算要包括 JSON、正文和所有附件，不能把 schema 上限当部署上传能力。超过限制用用户认可的其他渠道。

成功返回通常为原始 `responses`；工具没有承诺返回统一的 sent_id，邮件发送成功响应也不保证有新 ItemId。保存草稿成功仅表示保存，不能回答“已发送”。

当前没有 send_draft、update_draft 工具。不要把 create_draft 返回的 ID 传给不存在的接口，也不要把“后来重新发送同样内容”描述成发送了原草稿。

## 2. 回复

先 read_message 读取目标，核对真正发件人、正文和用户想回复哪封，再执行：

```json
{"tool":"reply_email","arguments":{"item_id":"ITEM_ID","body":"老师您好，我会在明天提交。谢谢！","body_type":"Text","reply_all":false,"confirm":true}}
```

默认 reply_all=false。回复全部会扩大收件人范围，只有用户明确要求或明确授权该范围才设 true。该接口没有 to、cc、bcc、subject、attachments 参数；如用户要改收件人或新增附件，应说明限制并在授权下使用 send_email 新邮件方案，不假装仍在原生回复线程中。

服务端负责获取最新 ChangeKey，Agent 不需要提供 change_key。不要传额外字段，schema 会拒绝。

## 3. 转发

```json
{"tool":"forward_email","arguments":{"item_id":"ITEM_ID","to":["recipient@example.com"],"body":"供你参考。","body_type":"Text","confirm":true}}
```

先看清原信包含什么，确认用户授权的外发目的地。转发可能包含原信正文及附件，由上游处理；不要承诺仅转发你写的说明。此接口没有 cc、bcc 或附件筛选参数。用户要求只发部分内容时，准备新邮件并明确实际共享内容。

## 4. 已读、旗标和分类

```json
{"tool":"mark_read","arguments":{"item_ids":["ITEM_ID"],"read":true}}
```

read=false 标未读。`set_flag` 使用相同 item_ids，加 `flagged:true` 或 false。

```json
{"tool":"categorize_messages","arguments":{"item_ids":["ITEM_ID"],"categories":["课程","待办"]}}
```

分类操作是**替换全部分类**，不是追加；[] 清空分类。当前 read_message 不提供可靠的现有分类字段，因此“加一个分类并保留其他分类”不能保证做到，先说明限制，不盲目替换。

所有 item_ids 批量为 1–20 项；更大的已授权范围分批，每批成功后再继续，失败立即停止并核对。不能省略 ID 以表示全部邮件。

## 5. 移动与删除

先用 list_folders 找到目标的 FolderId.Id，或使用已支持的文件夹别名：

```json
{"tool":"move_messages","arguments":{"item_ids":["ITEM_ID"],"to_folder":"FOLDER_ID","confirm":true}}
```

通用 MoveItem 可能被学校 OWA 拒绝。失败不自动改成“复制再删除”，不调用不存在的复制工具。移动到 deleted/deleteditems 会走软删除接口。

```json
{"tool":"delete_messages","arguments":{"item_ids":["ITEM_ID"],"confirm":true}}
```

这里是移到已删除文件夹，没有永久删除或清空垃圾箱工具。对于已经位于已删除文件夹的邮件，不重复调用并假定行为不变。用户说“清理邮箱”时先明确范围和动作，不把它解释为删除全部。

移动后 ID 可能变化，后续从目标文件夹重新取 ID。删除或移动后验证范围应与用户授权一致。

## 6. 成功、失败与重复发送

- `isError` 未设置/false 且有预期结果，才可按响应报告成功。
- 超时、5xx、545、网络断开、非 JSON 或 `Batch may be partially applied` 不证明写入完全没发生。
- 发信结果不确定：用 sent 文件夹按时间、主题、收件人检索，再 read_message 核对内容；同名主题不足以证明同一封。暂时查不到可能是延迟，不能立刻重发。
- 删除/移动/分类结果不确定：只读核对源和目标邮件；无法确定就报告已知事实，请用户决定下一步。
- 不用“自动重试 3 次”处理写操作，不把原请求改为另一种破坏性操作来凑成功。
- 回答中注明实际完成了保存、发送、回复、转发、标记或移动的哪一种；部分失败要指出范围，不声称整批完成。
