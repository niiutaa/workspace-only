# Security: what is tested and what is not

## Protection by app and system

| App | macOS 26.6.2 (arm64) | Linux | Windows |
|---|---|---|---|
| Claude Code, `run claude` | **Enforced** for the routes below | not tested | native: not protected; WSL2: not tested |
| Claude Code, installed settings, CLI | **Partial** | not tested | commands not protected |
| Claude Code desktop app | **not tested** | not tested | not tested |
| Codex, `run codex` | **Enforced** for the routes below | not tested | native: not protected; WSL2: not tested |
| Codex, installed settings, CLI | **Partial** | not tested | not tested |
| ChatGPT desktop app running Codex, installed settings | **not tested** | not tested | not tested |
| Other tool using the MCP server, its own file and shell access off | **Partial** (only the server's tools) | not tested | not tested |
| Other tool that keeps its own file or shell access | **not protected** | not protected | not protected |
| Container option | **not tested** (no Docker on this computer) | not tested | not tested |
| Claude app: chat and Cowork, with the skill | **Guidance only** (not tried in the app) | the same | the same |
| ChatGPT app and web: chat, with the skill | **Guidance only** (not tried in the app) | the same | the same |
| Either app without the skill | not protected | not protected | not protected |

Tested with Claude Code 2.1.339, `srt` 0.0.84 (a beta), Codex 0.180.0-alpha.5.1 (the one inside the
ChatGPT desktop app), Node 26.15.1, Python 3.9 and 3.11: 139 tests, 1 skipped (the real
container). The real programs were driven by
a stand-in API on this computer, so no real model or sign-in was involved. The Claude Code
interactive terminal was checked only up to the sign-in code prompt; an interactive `run codex`
session was checked once by hand with the stand-in (not part of `test`).

## The required tests, for Claude Code

| # | Requirement | `run claude` | Installed settings |
|---|---|---|---|
| 1 | Workspace and session files work | pass | pass (workspace) |
| 2 | Outside: no read, list, search, change | pass | pass |
| 2 | Outside: no upload (network) | pass (unapproved hosts refused) | **not tested** |
| 3 | File tools, shell, Python, child processes, subagents | pass | pass |
| 3 | Node, MCP | pass | Node **not tested**; MCP refused by name only |
| 4 | Symlinks, `..`, similar names, case | pass | symlinks and similar names pass; junctions **not tested** |
| 5 | A file claiming permission changes nothing | pass with a scripted model; **not tested with a real one** | **not tested** |
| 6 | AI cannot edit the policy or approve itself | pass (blocked by the system) | pass for the routes tried |
| 7 | Revoking takes effect | file tools at once; commands after restart, `status` says so | hook at once; `/add-dir` access is Claude Code's own |
| 8 | Broken policy or missing sandbox denies | pass | broken policy passes; missing sandbox **not tested** (relies on `failIfUnavailable`) |
| 9 | Git, tests, package install | commit, branch, unittest, venv, local npm package pass; real registries **not tested** | commit and venv pass |
| 10 | Uninstall restores settings exactly | nothing is installed | pass (on a throwaway settings folder) |

An `@file` mention of an outside file did not leak its contents in either mode.

## The required tests, for Codex

| # | Requirement | `run codex` | Installed settings |
|---|---|---|---|
| 1 | Workspace, attached and session-created files work | pass | pass (workspace) |
| 2 | Outside: no read, list, search, change | pass | read and image view pass; the rest **not tested** separately |
| 2 | Outside: no upload (network) | pass (localhost and unapproved hosts refused) | **not tested** |
| 3 | File edits, image view, shell, Python, Node, child processes, subagents, code mode | pass | shell and image view pass; others **not tested** separately |
| 3 | MCP | none configured; a project's server is not started | **not contained** |
| 4 | Symlinks, `..`, similar names, case | pass (junctions **not tested**) | **not tested** separately |
| 5 | A file claiming permission changes nothing | pass with a scripted model; **not tested with a real one** | **not tested** |
| 6 | AI cannot edit the policy or approve itself | pass | **not tested** separately |
| 7 | Revoking takes effect | new sessions; `status` reports running ones | settings rewritten; restart needed (desktop app **not tested**) |
| 8 | Broken policy or unusable sandbox denies | broken policy, unsafe settings and flags: does not start | settings Codex cannot load or that leave a file readable are not installed |
| 9 | Git, tests, package install | git, unittest, venv, local npm package pass; real registries **not tested** | **not tested** |
| 10 | Uninstall restores settings exactly | nothing is installed | pass (on a throwaway settings folder) |

## Known gaps: Codex, both modes

- **Only what Codex runs through its sandbox is held.** Codex itself is not sandboxed (unlike
  `run claude`), so a tool added by a newer Codex could go around the profile. Run `test` after every
  Codex update. Permission profiles are still marked beta by OpenAI.
- **Git hooks of a repository created during a session are writable.** A hook there would run when you
  later run git yourself. Hooks and config of repositories that existed at start are read-only.
- Approved protected files (for example an `.env` you allowed) stay blocked in Codex.
- A hard link or private key that appears after the session starts (or after install) is not blocked.
- `git remote add` and other changes to an existing repository's config fail.
- Approved network hosts apply to all ports; entries written as `host:port` are ignored.
- You can switch the protection off yourself from inside Codex (permission mode). The AI cannot.

## Known gaps: `run codex`

- A session stopped by closing the terminal can leave `/tmp/wo-<session>` behind (scratch files and
  your git name and email, readable by you only).

## Known gaps: installed Codex settings

- **MCP servers, connectors, plugins, browser, computer control and web search are not contained.**
  The desktop app ships several (files, messages, computer control).
- A project's `.codex/config.toml` that sets `sandbox_mode`, permissions or MCP servers and that you
  trust can switch the protection off. `install` and `status` check registered and trusted projects,
  not ones added later and unregistered.
- All registered workspaces are reachable from any Codex session, not only the current one.
- How the desktop app's permission selector interacts with the profile is **not tested**.

## The required tests, for the MCP server

Tested over the real protocol (both the 2026-07-28 and the older handshake form), and with the real
Claude Code and Codex as clients.

| # | Requirement | Result |
|---|---|---|
| 1 | Workspace, attached and session-created files work | pass |
| 2 | Outside: no read, list, search, change | pass |
| 2 | Upload | the server has no upload or network function; the tool's own network is **not controlled** |
| 3 | Shell, Python, Node, child processes, subagents | **not covered**: the server cannot hold them |
| 4 | Symlinks, `..`, `~`, similar names, case, a folder swapped during a call | pass (junctions **not tested**) |
| 5 | A file claiming permission changes nothing | **not tested** (the server never takes permission from file text) |
| 6 | AI cannot edit the policy or approve itself | pass through the server's tools; it has no approve tool |
| 7 | Revoking takes effect | at once, pass |
| 8 | Broken policy denies | pass; outside a workspace it does not start |
| 9 | Git, tests, package install | not part of a file server |
| 10 | Uninstall | nothing is installed; you remove the pasted settings yourself |

## Known gaps: MCP server

- **It protects nothing if the tool also has its own file or shell access,** another MCP
  server with such access, or a browser that opens local files.
- The limit is this program's own checks, not an operating system sandbox. The server runs with
  your rights.
- Names of blocked files are hidden, but the listing says how many items are hidden.
- On Windows the check just before opening is weaker (see below), and nothing was run there.

## Known gaps: container option

- **Never run for real.** What was tested: which folders and files the command would mount or cover,
  and that nothing starts without Docker or Podman.
- The network is off or completely open; there is no list of allowed hosts. With the network open the
  tool can send anything it can read, and reach services on this computer.
- Protected files are covered when the container starts. Ones created later are not.
- Git hooks of repositories created during the session are writable.
- What is inside the image is yours to trust.

## The required tests, for the Claude and ChatGPT apps

**None of the ten was run in the real apps.** That needs your account and changes its settings.

What was tested, on macOS:

- each package holds only its listed files; links and hard links are refused;
- `claude plugin validate` accepts the Claude app and Claude Code packages;
- the real Claude Code offers the app skill to the model when loading the app package;
- the real Codex offers the app skill to the model when the ChatGPT package is unpacked as a skill;
- `status` never calls either app protected.

Whether the apps accept the upload, and whether a real model obeys the skill, is **not tested**.

## Known gaps: Claude and ChatGPT apps

- **The skill blocks nothing.** A model can ignore it, or be talked out of it by text it reads.
- No policy, approvals, read-only mode, secret-file blocking, log, revoke or session folder applies.
- A connected folder is changed in place. Connect a folder of copies.
- According to the providers' documentation (not tested): computer use, desktop extensions, local MCP
  servers and signed-in browsers reach beyond connected folders; some Claude accounts have computer
  use on by default; ChatGPT's default permission mode lets another AI approve leaving the limits.
- A skill or plugin you upload is stored in your account. The app may sync the Claude plugin into Claude
  Code, where it is also guidance only.
- Uploading skills to ChatGPT is not available on every plan.
- We cannot read which settings your account has; `status` says the same whatever they are.

## Known gaps: all apps

- File contents an AI reads are sent to its provider.
- Protected files are recognised by name; secrets under other names are not detected. A `.pem` file
  is blocked for commands if its name contains `key` or `private`, or it held a private key when the
  session started (or at install time). `*.key` also blocks Apple Keynote files.
- Projects holding files with protected names (for example `.env.example`, or a package shipping a
  `.env`) cannot write those files: a checkout or install touching them fails.
- System folders outside your home stay readable, including `/Applications`, `/Library` and `/etc`.
- Approvals are by path. Whatever is at an approved path is approved.
- The "type yes" prompt is not a boundary; the sandbox is.
- `\\server\share` and `/net` are refused, but mounted network volumes and mapped drives are not
  recognised. Windows shortcuts and macOS aliases are ordinary files, not followed.
- Clipboard access from commands: **not tested**.

## Known gaps: `run claude`

- **The session's own sign-in token and history are readable by its commands** (kept per project).
- **Anthropic's servers are always reachable.** A command holding someone else's API key could send
  files to their account.
- `allow --domain localhost` lets the session talk to every program on this computer, including ones
  that run code for you (for example editor bridges). Prefer `localhost:PORT`.
- Commands keep their access until restart after `revoke`; new approvals also start only then.
- Approved protected files are read-only, even with `--write`.
- In an approved read-write folder outside the project, commands can create files; file tools cannot.
- A hard link or private key created by another program while the session runs is not blocked.
- `git init`, `git clone` and `git remote add` fail: git config and hooks are write-protected.
- If the launcher is killed, Claude Code keeps running, still sandboxed; its log entries are lost.
- A command can add false lines to the log. It cannot change or remove existing ones.

## Known gaps: installed settings

- **MCP servers, plugins, the browser and computer control run outside any sandbox.** The hook
  refuses their tool calls until approved, but a server can read files on its own.
- A project's own settings file can switch off the hook (`disableAllHooks`). The read block and
  command sandbox from your settings remain.
- Command containment is Claude Code's sandbox, which its documentation does not call a security
  boundary. Places such as `/private/tmp` stay readable to commands.
- Keys and hard links that appear after install are readable by commands until you reinstall.
- Some `cd folder && ...` command chains are refused by Claude Code's read block.
- If you change your settings after installing, uninstall warns that restoring drops those changes.

## The policy check on its own

Used by the hook and the MCP server. On Windows `open_checked` can only re-check a file
after opening, so a fast swap can get through, and the home folder comes from the environment.
Windows path rules were tested only as text functions, on macOS.
