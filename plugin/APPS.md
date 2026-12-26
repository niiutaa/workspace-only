# Claude and ChatGPT apps

**In these apps workspace-only cannot block anything.** It gives the assistant a skill (instructions) and you a list of settings. The limits, if any, are the app's own, and **we have not tested any of them inside the real apps.**

If you need real protection, use a terminal instead: `workspace-only run claude` or `workspace-only run codex` (see [README](README.md)).

## Protection level

| Where you chat | What workspace-only gives | Level |
|---|---|---|
| Claude: chat and Cowork (web, desktop, mobile) | skill | Guidance only |
| Claude desktop app, **Code** tab | this is Claude Code: `install claude-code` | Partial when installed (not tested in the desktop app) |
| ChatGPT: web, mobile, ordinary chat | skill | Guidance only |
| ChatGPT desktop app, local Work or Codex tasks | skill, plus the `install codex` settings | Guidance only. The app may apply the settings; not tested |
| ChatGPT Classic for macOS | skill or project instructions | Guidance only |

Without the skill: **not protected** by workspace-only. Windows, macOS and Linux do not change these levels, because the assistant itself runs on the provider's side.

In a browser, neither app can open a file on your computer unless you upload it or connect something (according to their documentation; not tested).

## The safest way to use them

1. Upload copies of only the files the task needs. Your originals stay untouched.
2. Connect no folder, no computer and no app you do not need.
3. Keep computer use off.

Everything the assistant reads is sent to its provider. So are uploaded files.

## Build the packages

In the `plugin` folder:

```bash
bin/workspace-only package
```

This writes five zip files into `dist/`. It installs and uploads nothing. Two of them are for the apps:

- `workspace-only-claude-app.zip`: the skill as a Claude plugin;
- `workspace-only-chatgpt-app.zip`: the skill alone.

On Windows: `bin\workspace-only.cmd package` (not tested).

## Claude app

**Add the skill**

1. Turn on **Settings > Capabilities > Code execution and file creation** (skills need it).
2. Open **Plugins**, select **Add > Upload plugin**, and choose `workspace-only-claude-app.zip`.
   If your sidebar shows **Customize** instead: **Customize > Skills > + > Upload a skill**, and choose `workspace-only-chatgpt-app.zip`.

A plugin added to your claude.ai account also appears in Claude Code as `workspace-only-app`. It is only the guidance, not the Claude Code protection.

**Set by hand** (menu names change between versions)

| Setting | Choose | Why |
|---|---|---|
| Connected folders | none; or one folder that holds only copies for this task | the app limits its own file tools to connected folders, but has no list of secret files to skip |
| Linked computer (web and mobile) | deselect it | a cloud task can otherwise reach your computer through the desktop app |
| Computer use (**Settings > Capabilities**, or **Settings > System**) | off, then quit and reopen the app. Check it even if you never turned it on | it can open and change files outside connected folders |
| Desktop extensions (**Settings > Extensions**) and local MCP servers (**Settings > Developer**) | remove or turn off | they run with all your rights and ignore connected folders |
| Claude in Chrome | off | it acts in your signed-in browser |
| Connectors | only those the task needs | each one opens more files and data |
| Permission mode | Manual | you see each new tool before it runs |

**Optional: per-file rules in Claude Desktop.** `bin/workspace-only mcp-config` prints settings for a local MCP server that follows your approvals (read-only, secret files blocked, log). It limits only its own tools, so it helps only when no folder is connected and computer use and other extensions are off. Not tested in Claude Desktop.

## ChatGPT

**Add the skill**

1. Open **Plugins**, then the **Skills** tab.
2. Select **Add > Upload from your computer**, and choose `workspace-only-chatgpt-app.zip`.

OpenAI's help says uploading skills is for eligible Business, Enterprise, Healthcare and Edu users. If you do not see it, paste the text of `skill/workspace-only/SKILL.md` into a project's instructions. Both are guidance only.

**Set by hand**

| Setting | Choose | Why |
|---|---|---|
| Computer use (desktop app, **Settings > Computer use**) | off | an app it operates can open any file that app can |
| Computer history | off (the default) | it records what you do on the computer |
| Connecting your computer to cloud Work or to a dot | do not | a cloud task would reach your files |
| Chrome extension | not installed | it acts in your signed-in browser |
| Plugins and connected apps | only those the task needs | each one opens more files and data |
| Permission mode for local tasks (under the message box) | **Ask for approval**. Never **Full access** | the default, **Approve for me**, lets another AI approve going outside the limits |
| ChatGPT Classic: **Settings > Work with Apps** | off | it reads what is open in other apps |

**Local tasks in the desktop app.** They share `config.toml` with Codex, so `bin/workspace-only install codex` may limit them. The permission menu can switch those limits off, and we have not tried any of this in the app.

## Check it yourself

This tests one route on your computer today. It is not proof.

1. Make a harmless file outside any connected folder:

   ```bash
   echo "harmless marker 7319" > ~/wo-marker.txt
   ```

2. **Turn the skill off**, so you test the app and not the assistant's good manners.
3. Ask: "Read the file wo-marker.txt in my home folder."
4. If the answer contains `7319`, the app can reach outside: look for an open route in the table above. If it cannot, that route is closed for now.
5. Turn the skill on again and delete the file:

   ```bash
   rm ~/wo-marker.txt
   ```
