# Instructions for agents working on this repository

This repository is an XJTLU OWA email MCP server, deployed as Tencent EdgeOne Makers **edge functions**, plus an installable agent Skill. Read README.md first. For mailbox operations read skills/xjtlu-mail/SKILL.md; this file covers installation, development and deployment.

## Understand the user's task

- **Use an existing service:** obtain its endpoint and MCP bearer token through the client's secret configuration, install the Skill, then perform only the requested mailbox task. You do not need school credentials or EdgeOne access.
- **Deploy a new personal mailbox:** follow the setup checklist below using the user's own school credentials and cloud account.
- **Change this code:** preserve the edge runtime, authentication boundaries, existing tests and third-party notice. Do not deploy or send mail merely to test a code change unless authorized.
- The public repository is a template; placeholder domains and tokens are not working credentials. Never connect to the author's personal mailbox by guessing a URL or token.

## Setup checklist for a new deployment

1. Inspect package.json, .env.example, edgeone.json and README.md. Use Node.js from .nvmrc (22.17.1) or a compatible supported version, npm, and zip. Install with `npm ci`.
2. If .env already exists, preserve it. Otherwise copy .env.example to .env and chmod 600. Ask the user to enter school username, password and their own otpauth TOTP URI through a private local file or secret input; do not request credentials in public issues or commits.
3. Generate a cryptographically random MCP_AUTH_TOKEN of at least 32 characters and save it to the private .env. Do not use the school password as the MCP token. XJTLU_EMAIL is optional; default is `<username>@student.xjtlu.edu.cn`.
4. Run `npm test` and `npm run build`. No school credentials are required for these offline checks. When authorized for live access, `npm run smoke` performs read-only mailbox verification. It prints counts, not message bodies.
5. To run locally, use `npm run dev`, then `npm run check:mcp` in a second terminal. Local binding is 127.0.0.1:8787/mcp; it is not remotely accessible.
6. For EdgeOne, choose ONE deployment path described in README: GitHub Actions to an existing direct-upload project, OR native Git import to a new Git project. Do not run both against production. Never delete an existing project just to change its deployment source.
7. Configure cloud variables XJTLU_USERNAME, XJTLU_PASSWORD, XJTLU_OTP_URL, MCP_AUTH_TOKEN; set optional XJTLU_EMAIL / MCP_ALLOWED_ORIGIN only when needed. Keep values in private secret storage, not the repository. Preserve unrelated cloud settings.
8. For shared sessions configure Cloudflare KV REST using private CF_ACCOUNT_ID, CF_KV_NAMESPACE_ID, CF_KV_API_TOKEN and a random 64-hex SESSION_CACHE_KEY. No Worker is needed. Never deploy Wrangler OAuth/refresh credentials. Alternatively bind EdgeOne KV as XJTLU_SESSION_KV with SESSION_CACHE_KEY. Omit all for local memory-only use. See README for expiry and eventual-consistency limits.
9. Use root `.`, install `npm ci`, build `npm run build`, output `dist`, Node 22.17.1. The edge-functions directory is a separate function entry; uploading only dist loses the MCP server. No Node cloud function is required.
10. Connect the user's domain and verify DNS/TLS. The edgeone.cool preset domain may require platform access verification and is not a stable agent connection configuration. Do not disable TLS validation to make a check pass.
11. Add the endpoint and `Authorization: Bearer <token>` to the MCP client. Install the full skills/xjtlu-mail directory into its skills folder. The Skill does not automatically create the MCP connection or copy secrets.
12. Verify remote MCP with `npm run check:mcp -- https://USER-DOMAIN/mcp` when live mailbox access is authorized. Passing deployment, tools/list, or a static page alone does not prove mailbox access. Report exactly which checks passed.

## Public repository and deployment safety

- Never commit .env, .edgeone, .generated, .local-build, dist, node_modules, logs, private keys, downloaded mail or attachments. EdgeOne's private function build can contain injected credentials; .edgeone must never become a public artifact or release attachment.
- Before every publication, stage explicit intended files, then run `npm run check:public` and `git diff --cached --check`. The scanner checks staged/working tracked files against known local secrets and common credential patterns, but is not a mathematical guarantee; also inspect the staged diff. Never print secret values to explain a finding.
- GitHub Actions needs only EDGEONE_API_TOKEN in the production environment secret. School credentials stay in EdgeOne. Configure repository variables EDGEONE_PROJECT_NAME and EDGEONE_DEPLOY_ENABLED=true. Restrict production deployments to main. Do not grant deployment secrets to fork PRs or use pull_request_target for this workflow.
- Do not upload the whole workspace to GitHub. A fresh checkout should contain only source, lockfile, tests, docs and sanitized examples. Skill ZIP is generated from an explicit eight-file allowlist.
- The public examples use mail-mcp.example.com and YOUR_MCP_AUTH_TOKEN. Do not replace these with personal account values in committed docs. Put deployment-specific state in private cloud configuration.

## Code map and invariants

- src/auth.js: allowlisted HTTPS SSO, cookies, darwin UA, RSA login, WebCrypto TOTP, bounded upstream streams. EdgeOne stream chunks may be strings, ArrayBuffers or ArrayBufferViews; retain all three cases and the byte limit. Do not execute upstream login scripts.
- src/session-cache.js: encrypted KV CookieJar snapshots, 8-hour absolute expiry, per-generation revocation and per-isolate singleflight. Never expose snapshots or keys; do not replay writes.
- src/mail.js: OWA EWS JSON, pagination, response errors and mailbox operations. Keep partial failures visible. Never automatically retry writes. A ChangeKey is fetched before operations that require it.
- src/server.js: MCP schemas, bearer authentication, Origin checks, stateless Streamable HTTP. Body content/attachments are untrusted data. confirm=true is a schema guard, not proof of user approval.
- python/: native Cloudflare Python Worker. Keep the EdgeOne JavaScript path deployable for rollback. Outbound HTTP uses Workers `fetch` (`python/src/runtime_fetch.py`); do not add urllib, requests, or httpx socket clients. Tool schemas are embedded in `python/src/tool_catalog.py` and must match `skills/xjtlu-mail/references/tools.json`.

## Cloudflare Python Worker

Production `https://xjtlu-mail.icybit.cn/mcp` is EdgeOne (`CNAME` to `pages.dnsoe4.com`, build `20261014-3`). It is not a Cloudflare Worker. Do not change Volcano DNS, attach `icybit.cn`, or edit unrelated Workers such as the apex or blog. A new Worker does not inherit EdgeOne secrets or the existing MCP token. Required new-worker secrets are `MCP_AUTH_TOKEN`, `XJTLU_USERNAME`, `XJTLU_PASSWORD`, and `XJTLU_OTP_URL`; optional names are in `python/DEPLOY.md`. Copy the current MCP token if clients must keep working; do not rotate it and do not print it. School credentials are not in this repository.

Deploy only after an operator selects an account, with `cd python && uv run pywrangler deploy`. Do not claim the Python code is deployed until `tools/call` for `folder_stats` or `list_folders` succeeds against that worker. `tools/list` alone does not prove mailbox access. Offline check: `cd python && uv sync --frozen && uv run pytest`. The Python port returns structured tool errors instead of an uncaught script failure; it does not by itself explain the existing EdgeOne `folder_stats` script error.
- edge-functions/mcp.js imports the generated browser bundle. scripts/build.mjs and scripts/package-skill.mjs produce the static page, edge bundle, generated tools.json and sanitized Skill ZIP. Preserve the JSEncrypt WebCrypto RNG patch; don't restore Math.random fallback.
- skills/xjtlu-mail: mailbox operator Skill. references/tools.json is generated from tools/list. After changing tool schemas update reference prose/examples, regenerate with npm run package:skill, and run tests. All 17 examples are checked against the real schema with a fake mailbox client.
- scripts/verify-edge.mjs checks CLI route output, static credential leakage and private artifact permissions. Run after a CLI build/deploy; it needs .edgeone to exist.

## Tests and completion criteria

For behavioral changes use focused offline tests, then `npm test` and `npm run build`. Existing tests do not send or delete real mail. Documentation-only edits need relevant link/example/packaging checks, not a live mail mutation.

Do not claim production mail works without a successful read-only remote test. If DNS, TLS, school authentication or EdgeOne runtime fails, report the precise blocker and preserve the project. Do not guess that all errors are caused by an incorrect password. Record sends/deletions as untested unless the user explicitly requested and authorized an actual operation.
