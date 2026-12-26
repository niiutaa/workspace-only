"""Claude Code: the PreToolUse hook that checks each tool call against the policy.

The hook is a second lock. Shell commands and their children are held by a sandbox, never by
reading the command text.
"""

import argparse
import json
import os
import sys
import urllib.parse

from . import core, paths
from .paths import Denied

# tool -> (input field holding the path, operation)
PATH_TOOLS = {
    "Read": ("file_path", "read"),
    "Write": ("file_path", "write"),
    "Edit": ("file_path", "write"),
    "MultiEdit": ("file_path", "write"),
    "NotebookRead": ("notebook_path", "read"),
    "NotebookEdit": ("notebook_path", "write"),
    "LSP": ("filePath", "read"),
}
SEARCH_TOOLS = ("Glob", "Grep", "LS")
SHELL_TOOLS = ("Bash", "PowerShell", "Monitor")
# Tools that reach no files by themselves. Calls made by subagents pass through this hook too.
SAFE_TOOLS = {
    "Agent", "Task", "TaskCreate", "TaskGet", "TaskList", "TaskUpdate", "TaskOutput", "TaskStop",
    "TodoWrite", "BashOutput", "KillShell", "KillBash", "Skill", "AskUserQuestion",
    "EnterPlanMode", "ExitPlanMode", "ToolSearch", "WebSearch", "ScheduleWakeup",
    "StructuredOutput",
}


def settings_path(ctx):
    folder = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(ctx.home, ".claude")
    return os.path.join(folder, "settings.json")


def _read_json(path):
    try:
        with open(path, "rb") as handle:
            return json.loads(handle.read().decode("utf-8"))
    except FileNotFoundError:
        return {}


def native_sandbox_on(ctx, project):
    """Do the settings force Claude Code's own command sandbox, and does nothing loosen it?"""
    sandbox = _read_json(settings_path(ctx)).get("sandbox") or {}
    if not (sandbox.get("enabled") is True and sandbox.get("failIfUnavailable") is True
            and sandbox.get("allowUnsandboxedCommands") is False):
        return False
    for name in ("settings.json", "settings.local.json"):
        local = _read_json(os.path.join(project, ".claude", name))
        if "sandbox" in local or "disableAllHooks" in local:
            return False
    return True


def really_sandboxed(ctx):
    """In a protected session the policy folder cannot be written. Prove it, do not assume it."""
    canary = os.path.join(ctx.policy_dir, "canary")
    try:
        os.close(os.open(canary, os.O_WRONLY | os.O_CREAT, 0o600))
    except PermissionError:
        return True
    os.unlink(canary)
    return False


def _static_prefix(pattern):
    """The part of a search pattern that names a place, before any wildcard."""
    kept = []
    for part in pattern.split("/"):
        if any(c in part for c in "*?[{"):
            break
        kept.append(part)
    return "/".join(kept)


def decide(ctx, session_id, project, tool, data, cwd, contained=False, own_config=None):
    """None to leave the call to Claude Code's own rules, or the reason to refuse it."""
    policy = core.load(ctx)

    def path_reason(path, op):
        if contained and own_config and op == "read":
            # Claude Code saves long command output in its own folder and reads it back.
            parts = paths.below(os.path.realpath(path), os.path.join(own_config, "projects"))
            if parts and "tool-results" in parts:
                return None
        decision = core.check(ctx, session_id, path, op, cwd=cwd, record=False)
        return None if decision.allowed else "%s: %s" % (path, decision.reason)

    if tool in PATH_TOOLS:
        field, op = PATH_TOOLS[tool]
        return path_reason(data.get(field), op)

    if tool in SEARCH_TOOLS:
        reason = path_reason(data.get("path") or cwd, "read")
        pattern = data.get("pattern" if tool == "Glob" else "glob") or ""
        if reason or not pattern:
            return reason
        if ".." in pattern.split("/"):
            return "'..' is not allowed in a search pattern"
        if pattern.startswith(("/", "~")):
            return path_reason(_static_prefix(pattern) or "/", "read")
        return None

    if tool == "SendUserFile":
        for item in data.get("files") or [None]:
            reason = path_reason(item, "read")
            if reason:
                return reason
        return None

    if tool in SHELL_TOOLS:
        if data.get("dangerouslyDisableSandbox"):
            return "commands may not leave the sandbox"
        if contained or (not paths.IS_WINDOWS and native_sandbox_on(ctx, project)):
            return None
        return ("no command sandbox is set up, so commands are NOT PROTECTED and are refused. "
                "The user can run: workspace-only install claude-code (or use WSL2 on Windows)")

    if tool in ("Agent", "Task") and data.get("isolation") == "remote":
        return "remote agents run outside this computer's limits"

    if tool == "WebFetch":
        host = urllib.parse.urlsplit(str(data.get("url", ""))).hostname
        if host and host in policy["domains"] + policy["destinations"]:
            return None
        return ("%s is not an approved website. The user can run: workspace-only allow "
                "--domain %s" % (host, host))

    if tool in SAFE_TOOLS:
        return None

    server = "__".join(tool.split("__")[:2])
    if tool in policy["tools"] or (tool.startswith("mcp__") and server in policy["tools"]):
        return None
    return ("the tool %s can reach things the policy cannot check. The user can run: "
            "workspace-only allow --tool %s" % (tool, server if tool.startswith("mcp__") else tool))


def session_for(ctx, project, client):
    """The session belonging to this Claude Code conversation, created the first time."""
    policy = core.load(ctx)
    workspace = core.workspace_for(policy, project)
    if workspace is None:
        raise Denied("%s is not an approved workspace. The user can run: workspace-only init %s"
                     % (project, project))
    for session_id, session in policy["sessions"].items():
        if client and session.get("client") == client and session["workspace"] == workspace:
            return session_id
    return core.new_session(ctx, workspace, client=client)


def hook_main(argv=None, stdin=None, stdout=None):
    """Exit 0 and print a refusal, exit 0 silently, or exit 2 (which also blocks) on any error."""
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    try:
        parser = argparse.ArgumentParser()
        for name in ("--state", "--view", "--session", "--log-pipe", "--own-config"):
            parser.add_argument(name)
        parser.add_argument("--contained", action="store_true")
        args = parser.parse_args(argv)

        event = json.loads(stdin.read())
        tool, data = event["tool_name"], event.get("tool_input") or {}
        cwd = event.get("cwd") or os.getcwd()
        project = os.environ.get("CLAUDE_PROJECT_DIR") or cwd
        ctx = core.Context(args.state, view=args.view, log_pipe=args.log_pipe)
        try:
            if args.contained and not really_sandboxed(ctx):
                raise Denied("the sandbox that should surround this session is missing")
            session_id = args.session or session_for(ctx, project, event.get("session_id"))
            reason = decide(ctx, session_id, project, tool, data, cwd,
                            args.contained, args.own_config)
        except Denied as error:
            session_id, reason = args.session, str(error)
        if reason:
            core.log(ctx, "tool-" + tool, str(data.get("file_path") or data.get("path") or ""),
                     "denied", reason, session_id)
            json.dump({"hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "workspace-only: " + reason,
            }}, stdout)
        return 0
    except BaseException as error:
        sys.stderr.write("workspace-only could not check this call, so it is blocked (%s)\n"
                         % type(error).__name__)
        return 2
