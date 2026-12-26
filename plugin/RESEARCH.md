# workspace-only: Phase 1 research

Docs read on 2026-12-26. Nothing here has been tested yet. Levels marked `*` are what the docs
suggest is achievable, not proven protection.

This Mac: macOS 26.6.2 (arm64), Claude Code 2.1.339, Python 3.11.5. Not installed: Codex, Node,
Docker, Podman. No Linux or Windows machine available.

## The four points to verify

| Claim | Result |
|---|---|
| Claude Code's sandbox covers shell commands, not built-in file tools, and not native Windows | Confirmed. Docs also say it "isn't a security boundary". |
| Codex reads broadly by default; permission profiles can restrict it | Confirmed (the first half by implication: the lockdown example has to add `":root" = "deny"`). Profiles are beta. |
| ChatGPT custom connections need a remote MCP server and cannot restrict other tools | Mostly right. A server URL, or a Secure MCP Tunnel to a private server. I found no way to restrict ChatGPT's other tools. |
| Claude and ChatGPT in a browser cannot open local files unless I upload or connect | Needs care. A linked computer counts as connected, and Claude can link one automatically. |

## Findings that shape the design

### Claude Code
- Sandbox covers Bash, PowerShell, Monitor and their children. Reads the whole disk by default.
- Outside the sandbox: file and web tools, command hooks, local MCP servers, plugin LSP servers and
  monitors, mods, computer use, `excludedCommands`, `!` commands, unsandboxed retries.
- `sandbox.failIfUnavailable: true` refuses to start without a sandbox.
  `sandbox.allowUnsandboxedCommands: false` removes the retry.
- `permissions.blockReadsOutsideWorkingDirectories: true` (2.1.257+) limits file tools to the working
  folders, and blocks sandboxed commands from home and mount folders. System folders stay readable.
- Deny rules always beat allow rules. Read deny rules are "best effort" for Grep and Glob.
- Hooks: `onFailure: "block"` (2.1.295+) makes a broken hook deny. Hooks also run in subagents.
  A user can set `disableAllHooks`; only managed hooks survive that.
- Plugins carry skills, hooks, MCP servers and more. No documented way to set permissions or sandbox
  settings, so the installer must.
- The sandbox runtime (`srt claude`, beta) puts the whole process, including file tools, hooks and MCP
  servers, inside Seatbelt or bubblewrap. It needs Node. Windows support is alpha.
- Credential folders are hidden from sandboxed commands by default only from 2.1.341 (this Mac: 2.1.339).

### Codex
- `default_permissions` + `[permissions.<name>]`; values `read`, `write`, `deny`; tokens `:root`,
  `:minimal`, `:workspace_roots`, `:tmpdir`.
- If `sandbox_mode` appears in any loaded config, or `--sandbox` is passed, the profile is ignored.
- Domain rules need `features.network_proxy = true`; otherwise "network on" means unrestricted.
- Profiles do not cover MCP servers, connectors, browser, computer use, web search, or approved
  escalations.
- Windows: MXC or `elevated` work; `unelevated` cannot deny reads. Deny globs only match files that
  exist when the process starts (Linux, WSL, Windows).
- Hooks miss hosted tools such as web search, need a trust review, and are "not a complete enforcement
  boundary". Plugins: skills, hooks, MCP. Skills: `~/.agents/skills` or `.agents/skills`.

Observed with Codex 0.180.0-alpha.5.1 on this Mac (step 3), beyond or unlike the documentation:

- `-c default_permissions=...` on the command line, or setting it in the same file, held even with a
  `sandbox_mode` present; a trusted project's `sandbox_mode` in a higher layer did switch it off.
- With absolute paths (not `:workspace_roots`), `.git/hooks`, `.git/config` and `.codex` are writable
  unless the profile says otherwise.
- `:minimal` includes read and write of `/private/tmp`; deny it with `:slash_tmp`.
- Renaming a folder that contains a denied path is refused. Creating a hard link to outside is refused.
- Node.js needs read access to `/System/Library/OpenSSL`.
- `codex login` does not accept `--profile`.
- Plugin format: `.codex-plugin/plugin.json` plus `.agents/plugins/marketplace.json`.

### MCP (step 4)
- The 2026-07-28 revision removed the `initialize` handshake: each request carries the protocol
  version, and servers must answer `server/discover`. Claude Code 2.1.339 and Codex 0.180.0 both use
  it. The server also answers the older handshake.
- With `approval_policy = "never"`, Codex refuses an MCP tool that writes unless the server has
  `default_tools_approval_mode = "approve"` (observed; see the README).

### Claude and ChatGPT apps
- Cowork limits file access to folders you connect. Computer use, desktop extensions and local MCP
  servers are not limited to them.
- Claude chat loads plugin skills and connectors, and skips agents and hooks (except in the combined
  chat/Cowork experience).
- ChatGPT desktop local tasks use the Codex sandbox, but the permission mode can be changed in the
  composer, and "Approve for me" lets an AI reviewer approve going outside it.
- ChatGPT "Local computer access with Work Cloud" is an opt-in that lets cloud tasks use your computer.

Checked again for step 5:
- Claude conversations now usually run in the cloud and reach the computer through the desktop app.
- Chat and Cowork refuse a plugin that has a `bin/` folder, so the app package is skill-only. A plugin
  uploaded to the account is also synced into Claude Code.
- Claude computer use is on by default on some accounts.
- ChatGPT: uploading skills is for eligible Business, Enterprise, Healthcare and Edu users. The desktop
  app reads the same `config.toml` as Codex.
- ChatGPT Classic for macOS can still read other apps ("Work with Apps").

### Operating systems
- macOS Seatbelt, Linux/WSL2 bubblewrap. Hard links: on Linux, an existing hard link inside a
  writable folder reaches the outside file; on macOS the sandbox runtime promises nothing.

## Not verified
- (Verified in step 3: Codex image viewing and `apply_patch` obey the profile.)
- Since tested (step 2, Claude Code 2.1.339): an `@` mention of an outside file did not leak its
  contents, with the sandbox around the whole app or with the installed settings.
- ChatGPT plan eligibility for custom MCP servers (sources disagree).
- Claude desktop app on Linux. (OpenAI documents a ChatGPT desktop app for Linux; nothing was run there.)
- Whether either app accepts the built packages, obeys the skill, or applies the settings.
- Gemini CLI (search summary only: default macOS profile allows broad reads).

## Sources
- https://code.claude.com/docs/en/sandboxing
- https://code.claude.com/docs/en/sandbox-reference
- https://code.claude.com/docs/en/sandbox-environments
- https://code.claude.com/docs/en/permissions
- https://code.claude.com/docs/en/settings-reference
- https://code.claude.com/docs/en/hooks
- https://code.claude.com/docs/en/plugins/components
- https://github.com/anthropics/sandbox-runtime
- https://learn.chatgpt.com/docs/permissions
- https://learn.chatgpt.com/docs/sandboxing
- https://learn.chatgpt.com/docs/hooks
- https://learn.chatgpt.com/docs/windows/windows-sandbox
- https://learn.chatgpt.com/docs/build-skills
- https://learn.chatgpt.com/docs/computer-use
- https://learn.chatgpt.com/docs/enterprise/chatgpt-work-local-security
- https://learn.chatgpt.com/docs/enterprise/cloud-local-access
- https://developers.openai.com/api/docs/guides/custom-mcp-server
- https://claude.com/docs/cowork/safety
- https://claude.com/docs/plugins/overview
- https://claude.com/docs/plugins/build
- https://claude.com/docs/plugins/platform-support
- https://claude.com/docs/skills/how-to
- https://claude.com/docs/cowork/surfaces
- https://support.claude.com/en/articles/12512180-use-skills-in-claude
- https://support.claude.com/en/articles/14128542-let-claude-use-your-computer-in-cowork
- https://learn.chatgpt.com/docs/plugins
- https://learn.chatgpt.com/docs/permission-modes
- https://learn.chatgpt.com/docs/customization/computer-history
- https://help.openai.com/en/articles/20001066-skills-in-chatgpt
- https://help.openai.com/en/articles/10119604-work-with-apps-on-macos
