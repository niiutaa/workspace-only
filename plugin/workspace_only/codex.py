"""Codex: the policy written as a permission profile, so Codex's own sandbox enforces it.

The profile holds Codex's commands, file edits, image viewing, code mode and subagents. It does not
hold MCP servers, connectors, the browser or computer control. `run codex` switches those off.

Codex drops a profile without a word if any loaded configuration contains `sandbox_mode`.
"""

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

from . import core, launch, paths
from .paths import Denied

NAME = "workspace-only"
APP_CODEX = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
# What common tools need beyond Codex's ":minimal" set. Only the ones that exist are added.
SYSTEM_READS = (
    "/System/Library/OpenSSL",  # Node.js
    "/Library/Developer", "/Applications/Xcode.app",  # git and python3 from Apple
    "/Library/Frameworks",  # python.org Python
    "/usr/local", "/opt/homebrew",
)
FEATURES_OFF = (
    "apps", "browser_use", "browser_use_external", "browser_use_full_cdp_access", "in_app_browser",
    "computer_use", "image_generation", "plugins", "remote_plugin", "memories",
)
# Arguments that would switch the protection off or replace our settings.
REFUSED_ARGUMENTS = (
    "--sandbox", "-s", "--dangerously-bypass-approvals-and-sandbox", "--yolo", "--full-auto",
    "--trust", "--config", "-c", "--profile", "-p", "--add-dir", "--cd", "-C", "--enable",
    "--ignore-user-config", "--remote", "--dangerously-bypass-hook-trust",
)


def find_codex(ctx):
    return launch.find("codex", [os.path.join(ctx.home, ".local", "node", "bin", "codex"),
                                 APP_CODEX])


def quote(text):
    return json.dumps(str(text), ensure_ascii=False)  # also a valid TOML basic string


def config_dir(ctx):
    return os.environ.get("CODEX_HOME") or os.path.join(ctx.home, ".codex")


# ---- the profile ----------------------------------------------------------------------------


def web_domains(policy):
    """Approved hosts. Codex cannot limit ports, so entries with a port are left out."""
    return sorted({d for d in policy["domains"] + policy["destinations"]
                   if ":" not in d and "/" not in d
                   and ("." in d or d == "localhost")})


def project_roots(folder, home):
    """The folder and each parent that Codex could treat as the project: it has .git or .codex.

    Stops at the home folder, whose .codex holds the user's own settings, not a project's.
    """
    found, current = [folder], os.path.dirname(folder)
    while current != home and current != os.path.dirname(current):
        if any(os.path.exists(os.path.join(current, n)) for n in (".git", ".codex")):
            found.append(current)
        current = os.path.dirname(current)
    return found


def git_folders(folders):
    for folder in folders:
        for root, directories, _ in os.walk(folder, followlinks=False):
            if ".git" in directories:
                directories.remove(".git")
                yield os.path.join(root, ".git")


def protected_globs(extra_names):
    names = list(launch.SANDBOX_NAMES) + list(extra_names)
    names += sorted(paths.SECRET_DIRS | paths.APP_DIRS)
    found = []
    for name in names:
        found += [name, "**/" + name]
    for name in sorted(paths.SECRET_DIRS | paths.APP_DIRS):
        found.append("**/" + name + "/**")
    return found


def profile(policy, granted, reads=(), writes=()):
    """The filesystem and network tables, as TOML.

    `granted` is [(path, "folder"/"file", "read"/"write")].
    """
    folders, files = {}, {}
    for path, kind, access in granted:
        table = folders if kind == "folder" else files
        if table.get(path) != "write":
            table[path] = access
    for root in list(folders) + list(files):
        if any(c in root for c in "*?[]{}"):
            raise Denied("Codex reads *?[]{} as wildcards; rename: " + root)

    flat = {":root": "deny", ":minimal": "read", ":slash_tmp": "deny"}
    flat.update({p: "read" for p in SYSTEM_READS if os.path.exists(p)})
    flat.update({p: "read" for p in reads})
    flat.update({p: "write" for p in writes})
    flat.update(files)
    for git in git_folders(folders):  # git runs these outside any sandbox
        for name in ("hooks", "config"):
            if os.path.exists(os.path.join(git, name)):
                flat[os.path.join(git, name)] = "read"
    for path in launch.files_to_block(list(folders)):
        if path not in files:
            flat[path] = "deny"
    flat.update({p: "deny" for p in policy["blocked"]["paths"]})

    lines = ["[permissions.%s.filesystem]" % NAME]
    lines += ["%s = %s" % (quote(p), quote(a)) for p, a in flat.items() if p not in folders]
    for folder, access in folders.items():
        lines += ["", "[permissions.%s.filesystem.%s]" % (NAME, quote(folder)),
                  '"." = %s' % quote(access)]
        lines += ['%s = "deny"' % quote(g) for g in protected_globs(policy["blocked"]["names"])]
    domains = web_domains(policy)
    lines += ["", "[permissions.%s.network]" % NAME,
              "enabled = %s" % ("true" if domains else "false")]
    if domains:
        lines += ["", "[permissions.%s.network.domains]" % NAME]
        lines += ['%s = "allow"' % quote(d) for d in domains]
    return "\n".join(lines) + "\n"


def git_identity(path):
    """Commands cannot read the real ~/.gitconfig, so give them just the name and email."""
    lines = ["[user]"]
    for key in ("name", "email"):
        try:
            value = subprocess.run(["git", "config", "--global", "user." + key],
                                   capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            value = ""
        if value:
            lines.append("%s = %s" % (key, quote(value)))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def command_path(ctx):
    node = launch.node_folder(ctx)
    found = ["/usr/local/bin", "/opt/homebrew/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    return ([os.path.join(node, "bin")] if node else []) + found


def runtime_reads(ctx):
    node = launch.node_folder(ctx)
    reads = [node] if node else []
    base = os.path.realpath(sys.base_prefix)
    if paths.below(base, ctx.home) is not None:
        reads.append(base)
    return reads


# ---- `run codex` ----------------------------------------------------------------------------


def session_config(ctx, session_id, temporary, directory):
    """Everything one protected Codex session needs, as TOML."""
    policy = core.load(ctx)
    workspace = policy["sessions"][session_id]["workspace"]
    if workspace not in policy["workspaces"]:
        raise Denied("this session's workspace has been revoked")
    home = os.path.join(temporary, "home")
    core.make_private_dir(home)
    gitconfig = os.path.join(home, ".gitconfig")
    git_identity(gitconfig)

    folder = ctx.session_dir(session_id)
    lines = [
        "default_permissions = %s" % quote(NAME),
        "developer_instructions = %s" % quote(
            "workspace-only limits which files this session can reach. Files the user attached "
            "are in %s. Outside the workspace, create files only in %s. A refusal is final."
            % (os.path.join(folder, "uploads"), os.path.join(folder, "created"))),
        'approval_policy = "never"',
        'approvals_reviewer = "user"',
        'web_search = "disabled"',
        "allow_login_shell = false",
        "check_for_update_on_startup = false",
        "", "[analytics]", "enabled = false",
        "", "[features]",
    ]
    lines += ["%s = false" % name for name in FEATURES_OFF]
    lines.append("network_proxy = %s" % ("true" if web_domains(policy) else "false"))
    lines += [
    ]
    # An untrusted project's .codex/ is not loaded: no sandbox_mode, no MCP servers.
    for root in sorted(set(project_roots(directory, ctx.home) +
                           project_roots(workspace, ctx.home))):
        lines += ["", "[projects.%s]" % quote(root), 'trust_level = "untrusted"']
    lines += [
        "", "[shell_environment_policy]", 'inherit = "core"',
        "", "[shell_environment_policy.set]",
    ]
    environment = {
        "HOME": home, "TMPDIR": temporary, "GIT_CONFIG_GLOBAL": gitconfig, "xcrun_nocache": "1",
        "PATH": os.pathsep.join(command_path(ctx)), "WORKSPACE_ONLY_SESSION": session_id,
    }
    lines += ["%s = %s" % (k, quote(v)) for k, v in environment.items()]
    granted = launch.grants(ctx, policy, session_id)
    skill = os.path.join(ctx.base, "homes", "codex", "skills", NAME)
    return "\n".join(lines) + "\n\n" + profile(
        policy, granted, reads=runtime_reads(ctx) + [skill], writes=[temporary])


def check_arguments(arguments):
    for argument in arguments:
        attached = argument[:2] in ("-s", "-c", "-p", "-C")  # as in -cKEY=VALUE
        if attached or argument.split("=")[0] in REFUSED_ARGUMENTS:
            raise Denied("%s would change or switch off the protection" % argument)


def prepare(ctx, session_id, directory):
    """Write the session's Codex settings. Returns (command, environment, view, temporary)."""
    if paths.IS_WINDOWS:
        raise Denied("native Windows is not supported yet: NOT PROTECTED. Run this inside WSL2")
    codex = find_codex(ctx)
    # One Codex home for all projects: one sign-in, and the sandbox cannot read it.
    codex_home = os.path.join(ctx.base, "homes", "codex")
    core.make_private_dir(codex_home)
    base = os.path.join(codex_home, "config.toml")
    if os.path.exists(base):
        with open(base, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        for word in ("sandbox_mode", "mcp_servers"):
            if word in text:
                raise Denied("%s contains %s, which would escape the protection; remove it"
                             % (base, word))
    temporary = os.path.realpath("/tmp/wo-%s" % session_id)
    core.make_private_dir(temporary)
    name = "wo-" + session_id
    try:
        text = session_config(ctx, session_id, temporary, directory)
        with open(os.path.join(codex_home, name + ".config.toml"), "w", encoding="utf-8") as handle:
            handle.write(text)
        skill = os.path.join(codex_home, "skills", NAME)
        core.make_private_dir(skill)
        shutil.copyfile(os.path.join(launch.CODE, "skills", NAME, "SKILL.md"),
                        os.path.join(skill, "SKILL.md"))
        view = os.path.join(ctx.policy_dir, "view-" + session_id)
        core.make_private_dir(view)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    command = [codex, "-p", name, "-c", "default_permissions=%s" % quote(NAME),
               "-c", 'approval_policy="never"']
    return command, dict(os.environ, CODEX_HOME=codex_home), view, temporary


def run(ctx, directory=None, arguments=(), **process):
    """Start Codex with a profile for a new session. Returns its exit code."""
    check_arguments(arguments)
    program = find_codex(ctx)
    if list(arguments[:1]) in (["login"], ["logout"]):  # signs the protected Codex in; no model
        home = os.path.join(ctx.base, "homes", "codex")
        core.make_private_dir(home)
        return subprocess.run([program] + list(arguments),
                              env=dict(os.environ, CODEX_HOME=home), **process).returncode
    directory = os.path.realpath(directory or os.getcwd())
    session_id = core.new_session(ctx, directory)
    command, environment, view, temporary = prepare(ctx, session_id, directory)
    sys.stderr.write("workspace-only: protected Codex session %s\n  session folder: %s\n" %
                     (session_id, ctx.session_dir(session_id)))
    try:
        with launch.running(ctx, session_id, view):
            return subprocess.run(command + list(arguments), cwd=directory, env=environment,
                                  **process).returncode
    finally:
        shutil.rmtree(temporary, ignore_errors=True)  # scratch files only
        with contextlib.suppress(OSError):
            os.unlink(os.path.join(environment["CODEX_HOME"], "wo-%s.config.toml" % session_id))


# ---- checking a configuration before trusting it --------------------------------------------


def self_test(ctx, codex, text):
    """Load the new settings in Codex itself and try to read a file it must not reach."""
    with tempfile.TemporaryDirectory(prefix=".wo-check-", dir=ctx.base) as folder:
        canary = os.path.join(folder, "canary")
        with open(canary, "w") as handle:
            handle.write("readable")
        home = os.path.join(folder, "codex")
        os.mkdir(home)
        with open(os.path.join(home, "config.toml"), "w", encoding="utf-8") as handle:
            handle.write(text)

        def sandbox(*command):
            return subprocess.run(
                [codex, "sandbox", "-P", NAME, "--"] + list(command), cwd="/",
                env=dict(os.environ, CODEX_HOME=home), capture_output=True, text=True, timeout=60)

        works = sandbox("/bin/echo", "started")
        if works.returncode or "started" not in works.stdout:
            raise Denied("Codex does not accept these settings, so nothing was changed: "
                         + works.stderr.strip()[-300:])
        if "readable" in sandbox("/bin/cat", canary).stdout:
            raise Denied("a file outside the boundary was still readable, so nothing was changed")
