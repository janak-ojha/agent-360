# GitHub, Gmail and Telegram connections

Open **Settings → MCP connections**. Three service cards replace the technical setup as the main view. Each card offers Connect, account identity/status, Check connection, Disconnect, and a collapsed Permissions and actions section. The previous local demo/custom HTTPS MCP workflow remains under **Advanced**. Other application pages and agent tools remain available.

## Client experience

Clients do not enter tokens, OAuth IDs, secrets, or chat IDs. The cards show a simple unavailable message until an administrator configures the corresponding service.

- **Connect Google:** choose a Google account and approve Gmail access. Read access is the default; the existing write-access checkbox adds drafting and sending.
- **Connect GitHub:** sign in and authorize the application. Default access is public repositories; Repository access offers an explicit private-repository option. Creating issues still requires opting into write access.
- **Connect Telegram:** open the generated bot link, press **Start**, and return to Agent-360. The page checks automatically, or the client can click **I've pressed Start**. The link expires after ten minutes and can be cancelled. No bot token or chat ID is shown to the client.

After connection, choose agent permissions and review actions in chat as before. Existing registrations, encrypted storage, connection checks, disconnect controls and Advanced custom MCP servers remain supported.

## Administrator setup, once

Set these backend environment variables privately. Only placeholders were added to `backend/.env.example`; no actual credential file was read or modified.

| Service | Required backend settings |
| --- | --- |
| Google/Gmail | `GMAIL_OAUTH_CLIENT_ID`, `GMAIL_OAUTH_CLIENT_SECRET` |
| GitHub | `GITHUB_OAUTH_CLIENT_ID`, `GITHUB_OAUTH_CLIENT_SECRET` |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME` |

**Google:** Enable Gmail API and register an OAuth client of type Web application. Register the exact frontend callback address, for example `http://localhost:5173/api/v1/mcp/services/gmail/callback`. Match the address the clients actually use, including localhost versus 127.0.0.1. The frontend proxy must forward `/api` to FastAPI. Testing consent apps must include the users as test users; public use can require Google's verification for the requested Gmail scopes. A Gemini API key is not an OAuth client secret.

**GitHub:** Register an OAuth App with a callback such as `http://localhost:5173/api/v1/mcp/services/github/callback`. Use an exact callback address. The authorization-code flow uses PKCE, an expiring one-use state, and the original authenticated browser session. The app verifies GitHub identity before saving the access token. Expiring tokens are refreshed server-side when GitHub supplies refresh credentials; rotated refresh tokens replace their predecessors. Default requested scope is `read:user`; public issue creation adds `public_repo`; explicit private access requests `repo`. Classic OAuth private-repository scope is broader than read-only access. GitHub shows that grant in its consent screen; Agent-360 separately enforces its write checkbox and per-action approval. If private access is off, the adapter filters private repositories and blocks explicitly addressed private repositories even if an older provider grant was broader.

**Telegram:** Create a dedicated bot with [@BotFather](https://t.me/BotFather), then configure its token and username on the backend. Do not run another updates poller or configure a webhook for this dedicated bot. This implementation polls `getUpdates` only while clients are linking and uses a persistent update cursor. It works locally without exposing a public webhook. Use one backend process for this polling workflow, consistent with the application's current scheduler. Shared-bot credentials remain in server settings; individual registrations store only an encrypted shared-bot marker and their linked destination. Rotating the shared bot/token requires reconnecting existing shared-bot accounts.

Google developer credentials and the previous GitHub/Telegram token-registration endpoints remain supported by the backend for compatibility; the client page no longer displays those developer forms.

## Supported tools

| Service | Read tools | Optional write tools |
| --- | --- | --- |
| GitHub | List ten recently updated accessible repositories, list ten open issues, read a small UTF-8 repository file | Create an issue |
| Gmail | Search up to ten message IDs; read headers, snippet, and available plain-text body by message ID | Create a plain-text draft; send one plain-text email to one recipient |
| Telegram | Bot information; configured chat information | Send text to the configured chat |

Write access defaults to off. To change connection-level write access, disconnect and reconnect with the desired checkbox. Choose an agent under Permissions and actions, enable individual tools, and select an action. The page generates ordinary fields from that tool's schema; users do not need to enter JSON. **Review in chat** creates a conversation with an explicit tool request. The existing approval card shows its exact arguments. Even read calls use the existing MCP approval flow. Users can also describe the action directly in chat: Auto/Groq/Gemini select an enabled tool, use the same approval flow, and explain the recorded result. The [agent execution loop](agent-loop.md) can chain several enabled actions per message; each MCP action needs its own approval and uncertain outcomes stop the loop.

The adapters expose the listed capabilities through an in-process MCP server using the official Python MCP SDK. They call fixed GitHub, Gmail and Telegram REST API endpoints behind that server. They are application adapters, not connections to GitHub's or Google's hosted MCP servers. They do not expose the entire provider API. Provider access limits and account subscriptions still apply.

## Storage, privacy and execution

Credentials are encrypted with Fernet and kept in a new `mcp_accounts` table. A private application key is created atomically as `mcp-vault.key` beside the checkpoint database, with file mode `0600`. Keep this key outside source control, on persistent storage, and back it up securely with the database. Restoring a database without its matching key requires reconnecting accounts. Access to both the key and database permits decryption; this is local encryption at rest, not an external secret-management service.

Each connection belongs to its authenticated user and workspace. Other members of the same workspace cannot list or invoke its private tools or change its registration. Legacy workspace-scoped custom servers retain their existing behavior. Agents receive only enabled tool aliases and arguments; credentials never appear in connection responses, run configuration, approvals, model prompts or tool results. Clients never enter developer credentials in the connection cards. The HTTP logger redacts Telegram bot tokens from request paths.

Disconnect disables the connection, invalidates tool versions and pending dispatch, removes stored credentials and cancels outstanding sign-in/link states. It does not delete historical results or revoke a token at GitHub/Google/Telegram; users can revoke the external grant or token in that service separately. Already dispatched remote actions cannot be undone by disconnecting.

Calls have bounded request/response sizes and timeouts, do not follow redirects, and do not use environment proxies. Existing execution ledger protection records dispatch before contacting a service. Failed or timed-out MCP calls remain uncertain and are not replayed automatically, to avoid duplicate emails/messages/issues. Connection checks are explicit network calls; listing the page does not probe accounts. Telegram linking polls only while a client is waiting. It accepts one-use Start parameters from private chats, binds them to the original valid app session, and ignores other messages. Cancelled/expired links and logged-out sessions cannot register an account.

## Backend routes

- `GET /api/v1/mcp/services`: list sanitized registrations and Gmail shared-setup availability.
- `POST /api/v1/mcp/services/{github|telegram}/connect`: legacy token registration, retained for API compatibility.
- `POST /api/v1/mcp/services/{gmail|github}/authorize`: start authenticated provider consent using shared administrator setup.
- `POST /api/v1/mcp/services/telegram/authorize`: create a private expiring bot Start link.
- `POST /api/v1/mcp/services/telegram/link/status`: poll for Start and finalize the owner's registration.
- `POST /api/v1/mcp/services/telegram/link/cancel`: remove a pending link.
- `GET /api/v1/mcp/services/{gmail|github}/callback`: validate provider/state/session, exchange code, verify identity and save registration.
- `POST /api/v1/mcp/services/{provider}/check`: verify access and update status.
- `PUT /api/v1/mcp/services/{provider}/permissions`: update an agent's allowed tools for this connection while preserving its other permissions.
- `DELETE /api/v1/mcp/services/{provider}`: disconnect and clear encrypted credentials.

All setup/invocation checks use fabricated credentials and mocked HTTP responses in tests. No real GitHub, Google or Telegram account was contacted or connected during implementation.

References: [GitHub OAuth](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps), [Telegram Start links](https://core.telegram.org/bots/features#deep-linking), [GitHub authenticated user API](https://docs.github.com/en/rest/users/users), [Google OAuth web-server flow](https://developers.google.com/identity/protocols/oauth2/web-server), [Gmail API](https://developers.google.com/workspace/gmail/api/reference/rest), [Telegram Bot API](https://core.telegram.org/bots/api).
