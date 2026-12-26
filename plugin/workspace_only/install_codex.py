"""Install and uninstall for everyday Codex (the CLI and the ChatGPT desktop app).

The user's config.toml is edited as text: our settings go between marker lines, and lines that
would switch the profile off are commented out. Nothing else is touched.
"""

import base64
import contextlib
import difflib
import json
import os
import re

from . import codex, core, install, launch
from .paths import Denied

START, END = "# >>> workspace-only >>>", "# <<< workspace-only <<<"
OFF = "# workspace-only turned this off: "
TABLE = re.compile(r"^\s*\[")
SANDBOX_MODE = re.compile(r"^\s*sandbox_mode\s*=")
TOP_KEYS = re.compile(r"^\s*(default_permissions|approval_policy|approvals_reviewer)\s*=")


def _record(ctx):
    return os.path.join(ctx.policy_dir, "install-codex.json")


def installed(ctx):
    return os.path.isfile(_record(ctx))


def block(lines):
    return "\n".join([START] + lines + [END]) + "\n"


def settings_blocks(ctx, policy, own_environment):
    """(top-level keys, tables) for the persistent profile: registered folders only."""
    granted = [(w, "folder", "write") for w in policy["workspaces"] if os.path.isdir(w)]
    granted += [(a["path"], a["kind"], a["access"]) for a in policy["approvals"]
                if a["scope"] == "project" and a["owner"] in policy["workspaces"]
                and os.path.exists(a["path"])]
    temporary = os.path.join(ctx.base, "tmp-codex")
    top = ['default_permissions = "%s"' % codex.NAME, 'approval_policy = "never"',
           'approvals_reviewer = "user"']
    tables = []
    if own_environment:
        core.make_private_dir(temporary)
        gitconfig = os.path.join(temporary, "gitconfig")
        codex.git_identity(gitconfig)
        tables += ["[shell_environment_policy.set]"]
        tables += ["%s = %s" % (k, codex.quote(v)) for k, v in (
            ("TMPDIR", temporary), ("GIT_CONFIG_GLOBAL", gitconfig), ("xcrun_nocache", "1"),
            ("npm_config_cache", os.path.join(temporary, "npm")),
            ("PIP_CACHE_DIR", os.path.join(temporary, "pip")))]
        tables.append("")
    skill = os.path.join(codex.config_dir(ctx), "skills", codex.NAME)
    tables.append(codex.profile(policy, granted, reads=codex.runtime_reads(ctx) + [skill],
                                writes=[temporary] if own_environment else []).rstrip("\n"))
    return top, tables


def merge(old, top, tables, network):
    """The user's text with our settings in it."""
    if "[permissions.%s" % codex.NAME in old or START in old:
        raise Denied("the configuration already has a workspace-only profile")
    if re.search(r"(?m)^\s*\[approval_policy", old):
        raise Denied("the configuration has an [approval_policy] table; remove it first")
    result, in_tables, features = [], False, False
    for line in old.splitlines(True):
        in_tables = in_tables or bool(TABLE.match(line))
        if SANDBOX_MODE.match(line) or (not in_tables and TOP_KEYS.match(line)) or (
                network and re.match(r"^\s*(features\.)?network_proxy\s*=", line)):
            line = OFF + line
        result.append(line)
        if network and re.match(r"^\s*\[features\]\s*(#.*)?$", line):
            result.append(block(["network_proxy = true"]))
            features = True
    body = "".join(result)
    if network and not features:
        if re.search(r"(?m)^\s*features\.", old):
            top = top + ["features.network_proxy = true"]
        else:
            tables = ["[features]", "network_proxy = true", ""] + tables
    if body and not body.endswith("\n"):
        body += "\n"
    return block(top) + body + block(tables)


def _trusted_projects(text):
    return [m.group(1) for m in re.finditer(r'(?m)^\s*\[projects\."([^"]+)"\]', text)]


LOOSENING = re.compile(r"(?m)^\s*(sandbox_mode|default_permissions)\s*=|^\s*\[?(permissions|mcp_servers)\b")


def loosening_projects(ctx, text, policy):
    """Project folders whose own settings would widen or drop the profile."""
    found = []
    folders = set(_trusted_projects(text))
    for workspace in policy["workspaces"]:
        folders.update(codex.project_roots(workspace, ctx.home))
    folders.discard(ctx.home)
    for folder in sorted(folders):
        try:
            with open(os.path.join(folder, ".codex", "config.toml"), encoding="utf-8",
                      errors="replace") as handle:
                if LOOSENING.search(handle.read()):
                    found.append(folder)
        except OSError:
            pass
    return found


def _paths(ctx):
    folder = codex.config_dir(ctx)
    return (os.path.join(folder, "config.toml"),
            os.path.join(folder, "skills", codex.NAME))


def plan(ctx):
    """(what will be shown, a function that applies it)."""
    if installed(ctx):
        raise Denied("already installed; uninstall first")
    policy = core.load(ctx)
    program = codex.find_codex(ctx)
    target, skill = _paths(ctx)
    before = install._bytes(target)
    try:
        old = (before or b"").decode("utf-8")
    except UnicodeDecodeError:
        raise Denied("%s is not readable text; nothing changed" % target)
    if os.path.exists(skill):
        raise Denied("%s already exists; move it away first" % skill)
    loose = loosening_projects(ctx, old, policy)
    if loose:
        raise Denied("these projects have settings in .codex/config.toml that would widen or "
                     "switch off the protection (sandbox_mode, permissions, mcp_servers): "
                     + ", ".join(loose))
    own_environment = not re.search(r"(?m)^\s*(\[shell_environment_policy|shell_environment_"
                                    r"policy\.)", old)
    top, tables = settings_blocks(ctx, policy, own_environment)
    new = merge(old, top, tables, bool(codex.web_domains(policy)))
    core.make_private_dir(ctx.base)
    codex.self_test(ctx, program, new)
    after = new.encode("utf-8")

    servers = sorted(set(re.findall(r'(?m)^\s*\[mcp_servers\.("[^"]+"|[\w-]+)\]', old)))
    difference = "".join(difflib.unified_diff(
        old.splitlines(True), new.splitlines(True), "current " + target, "new " + target, n=0))
    warnings = []
    if servers:
        warnings.append("These MCP servers run OUTSIDE the protection: " + ", ".join(servers))
    if not own_environment:
        warnings.append("You have your own shell_environment_policy, so it is kept; git may fail "
                        "to read your settings.")
    text = ("Install for Codex. This changes every local Codex session, including the ChatGPT "
            "desktop app.\nOnly registered workspaces and project approvals will be reachable, "
            "and Codex will never ask to leave the sandbox.\n\n%sAdd the skill to: %s\n"
            "Change %s:\n\n%s" %
            ("".join("WARNING: %s\n" % w for w in warnings), skill, target, difference))

    def apply():
        if install._bytes(target) != before:
            raise Denied("the settings changed while you were reading; run install again")
        core.make_private_dir(ctx.policy_dir)
        record = {
            "settings": target, "existed": before is not None,
            "before": base64.b64encode(before or b"").decode("ascii"),
            "after": base64.b64encode(after).decode("ascii"),
            "skill": skill, "made_folder": not os.path.isdir(os.path.dirname(target)),
            "own_environment": own_environment,
        }
        launch.write_json(_record(ctx), record)  # saved first, so a half install can be undone
        os.makedirs(skill)
        with open(os.path.join(launch.CODE, "skills", codex.NAME, "SKILL.md"), "rb") as source:
            data = source.read()
        with open(os.path.join(skill, "SKILL.md"), "wb") as out:
            out.write(data)
        if before is None:
            os.close(os.open(target, os.O_WRONLY | os.O_CREAT, 0o600))
        install._write(target, after)
        core.log(ctx, "install", target, "approved", "codex")

    return text, apply


def _load_record(ctx):
    if not installed(ctx):
        raise Denied("Codex support is not installed")
    with open(_record(ctx), encoding="utf-8") as handle:
        return json.load(handle)


def _ours(record):
    """The lines merge() put between the markers."""
    found, inside = set(), False
    for line in base64.b64decode(record["after"]).decode("utf-8").splitlines():
        if line == START:
            inside = True
        elif line == END:
            inside = False
        elif inside:
            found.add(line.strip())
    return found


def unmerge(text, ours):
    """Remove what merge() added. Raises if the markers are gone."""
    result, inside, found = [], False, False
    for line in text.splitlines(True):
        if line.rstrip("\r\n") == START:
            inside = found = True
        elif inside:
            inside = line.rstrip("\r\n") != END
            # Codex can write its own settings between our markers: keep those.
            if inside and line.strip() and line.strip() not in ours:
                result.append(line)
        else:
            result.append(line[len(OFF):] if line.startswith(OFF) else line)
    if not found or inside:
        raise Denied("the workspace-only markers are missing or damaged")
    return "".join(result)


def plan_uninstall(ctx):
    record = _load_record(ctx)
    target = record["settings"]
    original = base64.b64decode(record["before"]) if record["existed"] else None
    current = install._bytes(target)
    note = ""
    if current in (base64.b64decode(record["after"]), original):
        restored = original  # nothing else changed: put back the exact bytes
    else:
        try:  # Codex or you changed the file since: keep those changes, remove only ours
            restored = unmerge((current or b"").decode("utf-8"), _ours(record)).encode("utf-8")
            note = "The file changed after installing. Those changes are kept.\n"
        except (Denied, UnicodeDecodeError):
            restored = original
            note = ("WARNING: the workspace-only markers are gone, so the original file is put "
                    "back and later changes are lost.\n")
    difference = "".join(difflib.unified_diff(
        (current or b"").decode("utf-8", "replace").splitlines(True),
        (restored or b"").decode("utf-8", "replace").splitlines(True),
        "current " + target, "restored " + target, n=0))
    text = "Uninstall from Codex.\n\n%s%s %s\nRemove the skill %s\n\n%s" % (
        note, "Restore" if restored is not None else "Delete", target, record["skill"], difference)

    def apply():
        if install._bytes(target) != current:
            raise Denied("the settings changed while you were reading; run uninstall again")
        if restored is None:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(target)
        else:
            install._write(target, restored)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(os.path.join(record["skill"], "SKILL.md"))
        for folder in (record["skill"], os.path.dirname(record["skill"])) + (
                (os.path.dirname(target),) if record["made_folder"] else ()):
            with contextlib.suppress(OSError):
                os.rmdir(folder)  # only if empty
        os.unlink(_record(ctx))
        core.log(ctx, "uninstall", target, "approved", "codex")

    return text, apply


def _current(ctx):
    """(record, the installed text, the text it should be now)."""
    record = _load_record(ctx)
    text = (install._bytes(record["settings"]) or b"").decode("utf-8")
    policy = core.load(ctx)
    top, tables = settings_blocks(ctx, policy, record["own_environment"])
    mine = unmerge(text, _ours(record))
    return record, text, merge(mine, top, tables, bool(codex.web_domains(policy)))


def state(ctx):
    """What `status` should say about the installed settings."""
    if not installed(ctx):
        return "NOT PROTECTED (not installed)"
    try:
        record, text, wanted = _current(ctx)
        if loosening_projects(ctx, text, core.load(ctx)):
            return "NOT PROTECTED in a project whose .codex/config.toml loosens the settings"
        if text != wanted:
            return "OUT OF DATE: uninstall and install again, then restart Codex"
    except (Denied, OSError, UnicodeDecodeError) as error:
        return "NOT PROTECTED (%s)" % error
    return ("PARTIAL (profile holds commands and file tools; MCP, browser and computer control "
            "are not contained)")


def refresh(ctx):
    """After a revoke: rewrite our settings so new Codex sessions lose the access."""
    if not installed(ctx):
        return False
    record, text, wanted = _current(ctx)
    if text == wanted:
        return False
    install._write(record["settings"], wanted.encode("utf-8"))
    record["after"] = base64.b64encode(wanted.encode("utf-8")).decode("ascii")
    launch.write_json(_record(ctx), record)
    return True
