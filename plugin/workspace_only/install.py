"""Install and uninstall for Claude Code outside a protected session (terminal or desktop app).

Every change is shown first. The original settings are kept byte for byte and put back on
uninstall.
"""

import base64
import contextlib
import copy
import difflib
import json
import os
import shutil

from . import claude_code, core, launch, paths
from .paths import Denied


def _bytes(path):
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def _write(path, data):
    temporary = path + ".workspace-only-new"
    with open(temporary, "wb") as handle:
        handle.write(data)
    with contextlib.suppress(FileNotFoundError):
        shutil.copymode(path, temporary)
    os.replace(temporary, path)


def _record(ctx):
    return os.path.join(ctx.policy_dir, "install-claude-code.json")


def installed(ctx):
    return os.path.isfile(_record(ctx))


def _add(target, key, values):
    target[key] = target.get(key, []) + [v for v in values if v not in target.get(key, [])]


def new_settings(ctx, old, domains, block=()):
    """The user's settings with the protections added. Nothing of theirs is removed.

    `block` lists exact files to keep from commands (private keys, hard links).
    """
    settings = copy.deepcopy(old)
    app = os.path.join(ctx.base, "app")

    permissions = settings.setdefault("permissions", {})
    permissions["blockReadsOutsideWorkingDirectories"] = True
    permissions["disableBypassPermissionsMode"] = "disable"
    rules = ["%s(**/%s)" % (tool, name)
             for name in launch.SANDBOX_NAMES for tool in ("Read", "Edit")]
    rules += ["%s(/%s/**)" % (tool, ctx.policy_dir) for tool in ("Read", "Edit")]
    rules += ["Edit(/%s/**)" % app]
    _add(permissions, "deny", rules)

    sandbox = settings.setdefault("sandbox", {})
    sandbox["enabled"] = True
    sandbox["failIfUnavailable"] = True
    sandbox["allowUnsandboxedCommands"] = False
    filesystem = sandbox.setdefault("filesystem", {})
    _add(filesystem, "denyRead", [ctx.policy_dir] + list(block))
    _add(filesystem, "denyWrite", [ctx.base] + list(block))
    network = sandbox.setdefault("network", {})
    network["strictAllowlist"] = True
    web = [d for d in domains if "." in d and ":" not in d and "/" not in d]
    if web:
        _add(network, "allowedDomains", web)

    hook = launch.hook_command(app, ["--state", ctx.base])
    hooks = settings.setdefault("hooks", {})
    _add(hooks, "PreToolUse", [{"matcher": "*", "hooks": [hook]}])
    return settings


def plan(ctx):
    """(what will be shown, a function that applies it)."""
    if installed(ctx):
        raise Denied("already installed; uninstall first")
    policy = core.load(ctx)
    target = claude_code.settings_path(ctx)
    before = _bytes(target)
    try:
        old = json.loads(before.decode("utf-8")) if before and before.strip() else {}
        settings = new_settings(ctx, old, policy["domains"] + policy["destinations"],
                                launch.files_to_block(
                                    [w for w in policy["workspaces"] if os.path.isdir(w)]))
    except (ValueError, TypeError, AttributeError):
        raise Denied("%s is not settings this tool understands; nothing changed" % target)
    after = (json.dumps(settings, indent=2) + "\n").encode("utf-8")
    skill = os.path.join(os.path.dirname(target), "skills", "workspace-only")
    if os.path.exists(skill):
        raise Denied("%s already exists; move it away first" % skill)
    app = os.path.join(ctx.base, "app")
    difference = "".join(difflib.unified_diff(
        (before or b"").decode("utf-8").splitlines(True), after.decode("utf-8").splitlines(True),
        "current " + target, "new " + target))
    text = ("Install for Claude Code. This changes every Claude Code session for your account.\n\n"
            "Copy the program to: %s\nAdd the skill to:    %s\nChange %s:\n\n%s" %
            (app, skill, target, difference))

    def apply():
        if _bytes(target) != before:
            raise Denied("the settings changed while you were reading; run install again")
        core.make_private_dir(ctx.policy_dir)
        launch.copy_program(app)
        record = {
            "settings": target, "existed": before is not None,
            "before": base64.b64encode(before or b"").decode("ascii"),
            "after": base64.b64encode(after).decode("ascii"),
            "skill": skill, "app": app,
            "made_folder": not os.path.isdir(os.path.dirname(target)),
        }
        launch.write_json(_record(ctx), record)  # saved first, so a half install can be undone
        os.makedirs(skill)
        shutil.copyfile(os.path.join(app, "skills", "workspace-only", "SKILL.md"),
                        os.path.join(skill, "SKILL.md"))
        _write(target, after)
        core.log(ctx, "install", target, "approved", "claude-code")

    return text, apply


def plan_uninstall(ctx):
    if not installed(ctx):
        raise Denied("Claude Code support is not installed")
    with open(_record(ctx), encoding="utf-8") as handle:
        record = json.load(handle)
    target = record["settings"]
    before = base64.b64decode(record["before"])
    current = _bytes(target)
    changed = current not in (base64.b64decode(record["after"]), before if record["existed"]
                              else None)
    difference = "".join(difflib.unified_diff(
        (current or b"").decode("utf-8", "replace").splitlines(True),
        before.decode("utf-8", "replace").splitlines(True), "current " + target,
        "restored " + target))
    text = "Uninstall from Claude Code.\n\n"
    if changed:
        text += ("WARNING: the settings were changed after installing. Restoring the original "
                 "also removes those later changes (shown below).\n\n")
    text += "%s %s\nRemove the skill %s\nRemove the program copy %s\n\n%s" % (
        "Restore" if record["existed"] else "Delete", target, record["skill"], record["app"],
        difference)

    def apply():
        if _bytes(target) != current:
            raise Denied("the settings changed while you were reading; run uninstall again")
        if record["existed"]:
            _write(target, before)
        else:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(target)
        shutil.rmtree(record["skill"], ignore_errors=True)
        for folder in (os.path.dirname(record["skill"]),) + (
                (os.path.dirname(target),) if record["made_folder"] else ()):
            with contextlib.suppress(OSError):
                os.rmdir(folder)  # only if empty
        shutil.rmtree(record["app"], ignore_errors=True)
        os.unlink(_record(ctx))
        core.log(ctx, "uninstall", target, "approved", "claude-code")

    return text, apply
