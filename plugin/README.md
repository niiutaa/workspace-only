# workspace-only

Limits AI assistants to the files you have given them.

> **All five build steps are done, but not everything is protected equally.** Claude Code and Codex
> can be held by the operating system. The Claude and ChatGPT apps get guidance only. Tested on
> macOS only; Linux and Windows are not tested. Read [SECURITY.md](SECURITY.md) before relying on it.

| You use | Start with | Level |
|---|---|---|
| Claude Code in a terminal | `run claude` | **Enforced** (tested routes, macOS) |
| Codex in a terminal | `run codex` | **Enforced** (tested routes, macOS) |
| the Claude or ChatGPT app | [APPS.md](APPS.md) | **Guidance only** |
| another AI tool | [Other AI tools](#other-ai-tools) | partial or none |

## Start here

1. Download the repository onto your computer. Nothing has to be built.
2. Open a terminal and follow the lines for your system.

**macOS.** Open Terminal. This must show 3.9 or newer:

```bash
python3 --version
```

**Linux** (not tested). Install Python 3.9+, Node.js, and for Claude Code also `bubblewrap` and
`socat`. On Ubuntu or Debian:

```bash
sudo apt install python3 nodejs npm bubblewrap socat
```

**Windows** (not tested). Native Windows is **not protected**. Install WSL2 from PowerShell run as
administrator, restart, then open Ubuntu and follow the Linux lines inside it:

```bash
wsl --install
```

Keep your projects inside the Linux side (for example `~/projects`), not under `/mnt/c`.

3. Set where this program is (once per terminal), then use the section for your app below:

```bash
WO=~/path/to/workspace-only/plugin
```

4. Check what you have at any time:

```bash
"$WO/bin/workspace-only" status
```

## Two ways to use it with Claude Code

| | `run claude` | `install claude-code` |
|---|---|---|
| Works in | a terminal | a terminal; the desktop app is not tested |
| What is held | all of Claude Code: file tools, commands, subagents, hooks, local MCP servers | file tools (by a hook) and commands (by Claude Code's own sandbox) |
| MCP servers, browser, computer control | inside the same sandbox | **not contained** |
| Level | **Enforced** by the operating system, for the tested routes | **Partial** |

Use `run claude` when it matters.

## Two ways to use it with Codex

Codex is also what runs inside the ChatGPT desktop app.

| | `run codex` | `install codex` |
|---|---|---|
| Works in | a terminal | every local Codex, including the desktop app (not tested there) |
| What is held | commands, file edits, image viewing, subagents, by Codex's own sandbox | the same |
| MCP servers, connectors, plugins, browser, computer control, web search | **switched off** | **not contained** |
| Level | **Enforced** by the operating system, for the tested routes | **Partial** |

Use `run codex` when it matters.

## Other AI tools

| Your tool | Use | What it gives |
|---|---|---|
| supports MCP, and you can switch off its own file and shell access | the MCP server | the AI reaches only allowed files |
| supports MCP, but keeps its own file or shell access | (the MCP server does not help) | **not protected** |
| has no sandbox of its own | the container option | only allowed folders exist inside; needs Docker or Podman; **not tested** |

## What you need

| System | Needed |
|---|---|
| macOS | Python 3.9+. For Claude Code: 2.1.295+, Node.js, `srt`. For Codex: 0.180 (the ChatGPT desktop app already includes it) |
| Linux | the same; Claude Code also needs `bubblewrap` and `socat` (not tested) |
| Windows | WSL2, then the Linux steps (not tested). Native Windows is **not protected** |

For Claude Code, install the sandbox program once (0.0.84 is the tested version):

```bash
npm install -g @anthropic-ai/sandbox-runtime@0.0.84
```

## Protected session

Run these in your own terminal, not inside an AI app.

```bash
"$WO/bin/workspace-only" init ~/path/to/project
```

```bash
cd ~/path/to/project && "$WO/bin/workspace-only" run claude
```

- The first time in each project, sign in inside the session: copy the link it shows into your
  browser and paste the code back. Each project keeps its own sign-in and history.
- Options for Claude Code go after `--`, for example `run claude -- --model opus`.
- The network is closed except to Anthropic. To install packages, approve their servers first:

```bash
"$WO/bin/workspace-only" allow --domain registry.npmjs.org
```

For Python packages approve `pypi.org` and `files.pythonhosted.org`.

## Everyday Claude Code

See every change first:

```bash
"$WO/bin/workspace-only" install claude-code --dry-run
```

Then install. It shows the changes again and asks:

```bash
"$WO/bin/workspace-only" install claude-code
```

This applies to **every** Claude Code session of your account: folders that are not a workspace get
nothing. `uninstall claude-code` puts your settings back byte for byte. After approving a path
outside the project, also run `/add-dir <path>` in Claude Code.

The repository is also a Claude Code plugin (skill and hook). On its own the plugin checks file
tools and refuses all commands; `install` adds the settings a plugin cannot.

## Protected Codex session

```bash
"$WO/bin/workspace-only" init ~/path/to/project
```

Sign in once. Protected Codex keeps its own sign-in, separate from your usual one:

```bash
"$WO/bin/workspace-only" run codex -- login
```

```bash
cd ~/path/to/project && "$WO/bin/workspace-only" run codex
```

- Codex asks about "Folder access": choose **Open restricted**. This keeps the project's own
  `.codex` settings, which could switch the protection off, from loading.
- Codex never asks to leave the sandbox. What is refused stays refused.
- Commands have no network. Approve a website with `allow --domain`, then start a new session.

## Everyday Codex and the ChatGPT desktop app

See every change first:

```bash
"$WO/bin/workspace-only" install codex --dry-run
```

```bash
"$WO/bin/workspace-only" install codex
```

Then restart Codex. **Every** local Codex session can now reach only your registered workspaces and
project approvals, all of them at once. `uninstall codex` puts your settings back. After `init` or
`allow --project`, uninstall and install again; `status` tells you when the settings are out of date.
Do not change the permission mode inside Codex: full access switches the protection off.

The repository is also a Codex plugin with the skill only. The skill alone protects nothing.

## MCP file server

```bash
"$WO/bin/workspace-only" init ~/path/to/project
```

This prints the settings to paste into your tool. It changes nothing in the tool itself:

```bash
"$WO/bin/workspace-only" mcp-config --folder ~/path/to/project
```

Then:

1. Paste them into the tool's MCP settings and restart the tool.
2. **Switch off the tool's own file, shell and web tools.** If you cannot, this protects nothing.
3. Give the AI the rules in [instructions/AGENTS.md](instructions/AGENTS.md), for example by copying
   that file into your project.

The AI can list, read, search, create and edit allowed files. It cannot delete, rename, run commands,
upload or approve anything. Each start of the server is a new session; to give that one session
access, use `allow --session <id>` (the AI can tell you the id).

Run `mcp-config` again after updating workspace-only: the server runs from a copy.

For Codex itself, prefer `run codex`. If you use this server in Codex with approval requests off, it
refuses the writing tools until you add `default_tools_approval_mode = "approve"` under the server.

## Container for tools without a sandbox

Needs Docker or Podman, and an image that contains your tool. This was **never run for real** here.

```bash
cd ~/path/to/project && "$WO/bin/workspace-only" container --image my-tool-image -- my-tool
```

- The workspace appears as `/work`, the session folder as `/session`, approvals under `/approved`.
- Protected files in them appear empty.
- There is no network. A cloud AI tool needs it: add `--allow-network` (you are asked to confirm).
  The network is then completely open. Pass a key with `--env NAME_OF_VARIABLE`.
- Without a working Docker or Podman nothing starts, and it says so.
- On Windows this is the way to hold a tool that has no sandbox; with neither this nor WSL2, the
  tool is **not protected**.

## Claude and ChatGPT apps

These apps run the assistant on the provider's side, so nothing on your computer can hold it. You get
a skill and a list of settings: see [APPS.md](APPS.md).

## Packages

```bash
"$WO/bin/workspace-only" package
```

This writes one zip per app into `dist/` and installs nothing: `claude-app`, `chatgpt-app`,
`claude-code`, `codex` and `other-tools`. The last three contain the program; unzip one and use its
`bin/workspace-only`. The safety tests come with the source folder only.

## Commands

| Command | What it does | Who may run it |
|---|---|---|
| `init <folder>` | register a workspace | you |
| `run claude`, `run codex` | start the app inside a sandbox | you |
| `mcp-config`, `mcp` | print the MCP settings; run the server (your tool does this) | anyone |
| `container --image <name> -- <command>` | run a tool in a container | anyone; `--allow-network` only you |
| `install`, `uninstall` with `claude-code` or `codex` | add or remove the settings (`--dry-run` only shows) | you |
| `allow <path>` | approve a path: read-only, this session. `--write`, `--project` widen it | you |
| `allow --domain`, `--destination`, `--tool` | approve a website, upload destination or MCP server | you |
| `revoke <path>` | remove an approval | you |
| `attach <path>` | copy a file or folder into the session's `uploads/` | you |
| `session new`, `session list`, `session delete <id>` | session folders | delete: you |
| `check <path>`, `upload-check <dest> <files>` | is it allowed, and why | anyone |
| `status`, `log` | what is accessible; recent denials and approvals | anyone |
| `package` | build one zip per app into `dist/` | anyone |
| `test` | run the safety tests (source folder only) | anyone |

`allow`, `revoke` and `attach` act on the newest session of the project you are in.

## Where things live

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/workspace-only` |
| Linux | `~/.local/share/workspace-only` |

`policy/` holds the policy and log, `sessions/` each session's `uploads/` and `created/`, `homes/`
the protected sessions' sign-in and history. Uninstall first, then delete this folder to remove
everything.
