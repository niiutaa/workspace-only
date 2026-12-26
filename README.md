# Workspace Only

Limits AI assistants (Claude, Claude Code, ChatGPT, Codex and others) to the files you have given
them.

| Folder | What is in it |
|---|---|
| [plugin/](plugin/) | the plugin for Claude Code and Codex, the command-line program, the MCP server and the tests |
| [skill/](skill/) | the skill on its own, for the Claude and ChatGPT apps |

## How much it protects

| You use | Level |
|---|---|
| Claude Code or Codex started with `workspace-only run` | **Enforced** by the operating system, for the tested routes |
| the same apps with installed settings | **Partial** |
| Claude and ChatGPT apps (the skill) | **Guidance only**: nothing is blocked |

Tested on macOS only. Linux, Windows and the container option are not tested. Read
[plugin/SECURITY.md](plugin/SECURITY.md) before relying on it.

## Start

- Setup for macOS, Linux and Windows: [plugin/README.md](plugin/README.md)
- Claude and ChatGPT apps: [plugin/APPS.md](plugin/APPS.md)

## Authors and rights

Made by **Nikita**, with Claude Code writing the code to Nikita's specification: see
[AUTHORS.md](AUTHORS.md).

© 2026 Nikita. **All rights reserved.** You may read the code here; using, copying or changing it
needs written permission. See [LICENSE](LICENSE).
