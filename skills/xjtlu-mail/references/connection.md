# 接入与故障处理

## 安装 Skill 和连接 MCP 是两件事

1. 解压包后，把整个 `xjtlu-mail` 目录放进目标 Agent 支持的 skills 目录，保留 SKILL.md 和 references 的相对路径。Codex 可放 `~/.codex/skills/xjtlu-mail/`；其他 Agent 以自身文档为准。
2. 在 Agent 的 MCP 连接设置中配置 Streamable HTTP 服务和 Authorization 请求头。可以从 `../assets/mcp-config.example.json` 复制配置。此模板是常见结构，客户端的实际字段可能不同。
3. 用部署者提供的 MCP Token 替换 `YOUR_MCP_AUTH_TOKEN`。占位符不会自动读取环境变量。优先通过客户端的秘密设置保存；不要把真实配置提交到仓库。
4. 让客户端重新加载连接和 Skill。工具发现成功后，执行一次只读 `folder_stats` 验证实际邮箱登录。

目标端点：`https://mail-mcp.example.com/mcp`。
本机开发端点：`http://127.0.0.1:8787/mcp`，仅在运行服务的那台机器上有效。

请求头格式：`Authorization: Bearer <MCP_AUTH_TOKEN>`。不把 Token 放查询参数。不要使用学校密码作为 MCP Token。

这是个人单邮箱固定 Token 模式：不需要 OAuth、浏览器登录、刷新令牌或 Agent 自己计算学校 OTP。服务端以部署配置登录学校邮箱，并在实例内维护临时会话。服务重启或新节点可能需要重新登录。

## MCP 协议说明

已经接入 MCP 的 Agent 应调用已注册工具，不必手工构造 HTTP 请求。仅在排查客户端连接时使用以下知识：

- 协议是 Streamable HTTP，路径 `/mcp`，不是 `/sse`。
- 客户端按 MCP 顺序执行 initialize、notifications/initialized、tools/list、tools/call。
- HTTP POST 的 Content-Type 为 application/json，Accept 应包含 application/json 和 text/event-stream。
- 本服务使用无状态 JSON 响应，不提供持续 GET 事件流；带有效 Token 的 GET/HEAD/DELETE 返回 405 是预期行为。不能用浏览器直接打开 `/mcp` 来判断它是否正常。
- 工具调用体为 `{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"folder_stats","arguments":{"folder":"inbox"}}}`；这不是 initialize 的替代步骤。
- 成功的 tools/list 只证明协议通道正常；folder_stats 成功才证明当次邮箱访问正常。

## 错误决策表

| 现象 | 意义与行动 |
|---|---|
| TLS 握手、DNS、证书错误 | 尚未进入 MCP。交给部署者检查域名、DNS、证书和平台；不要禁用 TLS 验证 |
| 401 Unauthorized | Token 缺失或不匹配，检查 Bearer 空格及客户端 header 配置；不要尝试学校密码 |
| 503 Configure MCP_AUTH_TOKEN | 服务端未正确配置至少 32 字符 Token，交给部署者处理 |
| 403 Forbidden origin | 浏览器 Origin 不被允许；由部署者按需要配置精确 MCP_ALLOWED_ORIGIN，不改成任意来源 |
| 404 或平台验证网页 | 地址、函数路由或 EdgeOne 默认域名验证问题；使用正式域名，不把平台 Cookie 当作永久连接方案 |
| 405 | 如果是 GET/HEAD/DELETE，属预期；工具操作必须通过 POST |
| 413 或请求大小错误 | EdgeOne 入口约 1 MiB；缩小附件/正文，不循环提交同一载荷 |
| 545 Error return from script | EdgeOne 运行时错误，需要平台日志；不能据此判断学校账号密码错 |
| isError=true | MCP 传输成功但工具失败，读取 text 中错误；不把其当作邮件内容 |
| 参数验证错误 | 对照实时工具 schema 修正字段、类型、日期、必填参数；不反复提交相同参数 |
| OWA_SESSION_EXPIRED | 服务端已清除缓存；只读请求可以重新调用一次。写请求先核对结果，不能自动重试 |
| Missing school SAMLRequest / SAMLResponse | 学校或 Microsoft 登录流程异常，由部署者检查，不自行访问任意重定向域名 |
| UIM rejected login / OTP 错误 | 服务端凭据、OTP、会话或上游认证问题；停止连续登录重试，让部署者排查 |
| UIM WAF challenge / 412 | 当前网络的 darwin UA 方案未通过；交给部署者，不在 Agent 端执行学校返回的挑战脚本 |
| Batch may be partially applied | 部分项目可能已变更；按原输入顺序对应错误 index，逐项核对，不重跑整批 |
| OWA 非 JSON / 超时 / 5xx | 只读查询可在短暂等待后重试一次；再次失败就报告。写操作结果可能未知 |

不要让 Agent 为修复连接去申请学校密码、轮换凭据、改云端配置或关闭安全校验，除非用户明确要求它承担部署工作。报告错误时保留状态码、工具名和失败阶段，不附 Token、Cookie、OTP、完整邮件正文。

## 会话缓存

服务端可用 Cloudflare KV 或 EdgeOne KV 加密保存 Cookie 和 Canary，Agent 无需管理学校登录。内存复用 15 分钟后优先恢复 KV，会话最长 8 小时；学校可能提前使其失效。正文、标题和附件仍从邮箱实时读取。`OWA_SESSION_EXPIRED` 后只读操作可重试一次，写操作先核实结果。KV 配置/读取错误交给部署者处理，不要循环调用或索要 Cookie。工具结果 `_meta.sessionCache` 只提供会话来源及缓存持久化状态，不含秘密。
