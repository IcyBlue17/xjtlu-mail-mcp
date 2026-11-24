# Cloudflare Python Worker

这是 XJTLU Mail MCP 的原生 Python Workers 实现。它在 Cloudflare Pyodide 里执行，出站请求使用 Workers `fetch`，不是用 Python 去包一层现有的 EdgeOne JavaScript 服务。

生产域名现在不由这个 Worker 提供服务。

## 现网事实

- `https://xjtlu-mail.icybit.cn/mcp` 的 CNAME 是 `xjtlu-mail.icybit.cn.pages.dnsoe4.com`。
- 未带 Token 的 `initialize` 返回 `401`，`Server: edgeone makers`，`X-MCP-Build: 20261014-3`。
- `icybit.cn` 的 DNS 在火山引擎，不在已读到的 Cloudflare 账号里。
- 已读 Cloudflare 账号里没有名为 mail 的 Worker，也没有 `icybit.cn` 域名。
- 因此不能从 Cloudflare 继承学校用户名、密码、OTP 或现网 MCP Token。EdgeOne 上的 secrets 也不会因为创建 Worker 而被复制。

不要修改 `icybit.cn` 的 DNS，不要给这个 Worker 绑定生产域名，也不要改动同账号里的其他 Worker。EdgeOne 构建 `20261014-3` 保持为回滚版本。

## 运行时

依据 Cloudflare Python Workers 文档（截至 2026-11-24）：

- 入口是继承 `WorkerEntrypoint` 的 `Default.fetch`。
- `compatibility_date` 为 `2026-11-24`，并打开 `python_workers`。该日期使用 Python 3.14 / Pyodide。本地测试可在 CPython 3.12 跑纯逻辑。
- 依赖和部署工具是 `uv` + `pywrangler`（`workers-py`）。`uv run pywrangler deploy` 会先同步 `pyproject.toml` 再调用 Wrangler。
- 运行时依赖为空。HTTP 只走 `workers.fetch`，不使用 urllib、requests 或 httpx 的 socket 传输。
- AES-GCM 会话缓存在 Worker 里走 WebCrypto；本地测试用相同的密文||16 字节 tag 布局，并用 Node `crypto` 对照。
- RSA PKCS#1 v1.5 密码加密使用 `crypto.getRandomValues` 生成填充，不用 `Math.random`。

配置在 `wrangler.jsonc`。没有 `account_id`、routes 或自定义域名。`workers_dev` 只给将来的验收主机，不表示已经部署。

## Secrets

新建 Worker 后单独写入。不要写进仓库、日志或 wrangler 配置。

必需：

| 名称 | 说明 |
|---|---|
| `MCP_AUTH_TOKEN` | 至少 32 字符。要兼容现有客户端就复制现网 Token，不要轮换。 |
| `XJTLU_USERNAME` | 学校 UIM 用户名。EdgeOne 里已有，本环境没有。 |
| `XJTLU_PASSWORD` | 学校密码。同上。 |
| `XJTLU_OTP_URL` | 自己的 `otpauth://totp/...` URI。同上。 |

可选：

| 名称 | 说明 |
|---|---|
| `XJTLU_EMAIL` | 默认 `<username>@student.xjtlu.edu.cn`。 |
| `MCP_ALLOWED_ORIGIN` | 浏览器客户端的精确 Origin。 |
| `SESSION_CACHE_KEY` | 64 位十六进制，和下面任一 KV 后端一起使用。 |
| `XJTLU_SESSION_KV` | Workers KV 绑定。需要在选定账号里自行绑定，不要假设沿用现网。 |
| `CF_ACCOUNT_ID` / `CF_KV_NAMESPACE_ID` / `CF_KV_API_TOKEN` | 可选的 KV REST。三项都缺省时只用内存。只配一部分会失败关闭。 |

父级目前只有现网 `MCP_AUTH_TOKEN` 的安全环境变量，没有学校 secrets。只写入 Token 时，`initialize` 和 `tools/list` 可以工作；任何邮箱 `tools/call` 会返回结构化的 `Missing XJTLU_USERNAME` / `XJTLU_PASSWORD` / `XJTLU_OTP_URL`，而不会让脚本直接崩溃。这还不是邮箱验收。

某个可读账号 `d9cb7eff2de449813852d47ab1d666f1`（Icymichiko）里有 KV 标题 `xjtlu-mail-sessions`，workers 子域可能是 `icymichiko`。这只是排查时看到的候选，不是已经选定的部署目标，也没有放进 `wrangler.jsonc`。

## 部署

操作者确认账号之后，在 `python/` 目录：

```sh
uv sync --frozen
uv run pywrangler login
uv run pywrangler secret put MCP_AUTH_TOKEN
uv run pywrangler secret put XJTLU_USERNAME
uv run pywrangler secret put XJTLU_PASSWORD
uv run pywrangler secret put XJTLU_OTP_URL
uv run pywrangler deploy
```

`secret put` 从交互输入或 shell 环境读取，不要把值写进命令行历史后提交。部署不会附带自定义域名。验收地址形如 `https://<worker>.<account-subdomain>.workers.dev/mcp`，以 Wrangler 实际输出为准。

回滚：不改 DNS 即现网仍走 EdgeOne。若要放弃新 Worker，只删除这个新建的 Worker，不要动其他服务。Wrangler 的 `deployments` / `rollback` 只作用于这个 Worker 自己的版本。

## 验证边界

离线，不访问学校或现网：

```sh
uv sync --frozen
uv run pytest
```

覆盖 17 个工具 schema、全部 Skill 示例、Bearer、Origin、`confirm=true`、分页、部分失败、ChangeKey、可恢复删除、加密会话，以及真实的 `tools/call` → `MailClient` → OWA `GetFolder` 路径。写操作只用 mock。意外异常返回 HTTP 200 的 `isError` 和 `structuredContent`（`code`、`retryable`、`write_uncertain`），日志会去掉 Bearer、otpauth 和密码字段。

还没有做、也不能从这次离线测试推断的事：

- 没有部署 Worker，没有 `workers.dev` 主机。
- 没有用现网 Token 调用生产 `folder_stats`。现网 `initialize` / `tools/list` 能 200，而 Grok 连接器的 `folder_stats` 报 `Error return from script`，根因仍未确认。Python 版只保证同类异常变成结构化 JSON，不表示学校登录、WAF 或 EdgeOne 超时已经修好。
- 没有学校凭据，就不能验证 UIM / OWA 登录。
- 线上即使以后部署，也只允许 `folder_stats`、`list_folders` 这类读取。不要用测试发送、回复、转发、删除、移动或标记已读。
