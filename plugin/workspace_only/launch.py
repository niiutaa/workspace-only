"""`workspace-only run claude`: the whole of Claude Code inside one operating system sandbox.

File tools, commands, their children, subagents, hooks and local MCP servers all inherit it.
The sandbox is Anthropic's sandbox runtime (`srt`): Seatbelt on macOS, bubblewrap on Linux.
"""

import contextlib
import hashlib
import json
import os
import select
import shutil
import stat
import subprocess
import sys
import threading
import urllib.parse

from . import core, paths
from .paths import Denied

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANTHROPIC = ["api.anthropic.com", "platform.claude.com", "console.anthropic.com", "claude.ai"]
PASS_THROUGH = ("TERM", "COLORTERM", "LANG", "LC_ALL", "LC_CTYPE", "ANTHROPIC_API_KEY",
                "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN")
MAX_BLOCKED_FILES = 1000


def find(program, extra=()):
    found = shutil.which(program) or next(
        (p for p in extra if os.access(p, os.X_OK)), None)
    if not found:
        raise Denied("%s was not found, so nothing was started (NOT PROTECTED)" % program)
    return found


def node_folder(ctx):
    """Where Node.js is installed, so commands can use it. Never a broad or protected folder."""
    node = shutil.which("node") or os.path.join(ctx.home, ".local", "node", "bin", "node")
    if not os.path.isfile(node):
        return None
    folder = os.path.dirname(os.path.dirname(os.path.realpath(node)))
    return None if core.refusal(ctx, folder, True) else folder


def grants(ctx, policy, session_id):
    """[(path, "folder"/"file", "read"/"write")] for one session, existing paths only."""
    workspace = policy["sessions"][session_id]["workspace"]
    found = [(ctx.session_dir(session_id), "folder", "write")]
    if workspace in policy["workspaces"]:
        found.append((workspace, "folder", "write"))
    for item in policy["approvals"]:
        owner = session_id if item["scope"] == "session" else (
            workspace if workspace in policy["workspaces"] else None)
        if item["owner"] == owner:
            found.append((item["path"], item["kind"], item["access"]))
    return [g for g in found if os.path.exists(g[0]) and not paths.has_link(g[0])]


def is_private_key(path):
    try:
        handle = paths.open_nofollow(path, os.O_RDONLY)
        with os.fdopen(handle, "rb") as incoming:
            return b"PRIVATE KEY" in incoming.read(65536)
    except (Denied, OSError):
        return True  # cannot tell, so keep it closed


def files_to_block(folders):
    """Existing files to block one by one: a second name, or a private key in a .pem file."""
    found = []
    for folder in folders:
        for root, _, files in os.walk(folder, followlinks=False):
            for name in files:
                full = os.path.join(root, name)
                with contextlib.suppress(OSError):
                    info = os.lstat(full)
                    if stat.S_ISREG(info.st_mode) and (
                            info.st_nlink > 1
                            or (name.lower().endswith(".pem") and is_private_key(full))):
                        found.append(full)
                if len(found) > MAX_BLOCKED_FILES:
                    raise Denied("too many files under %s to block one by one, so nothing was "
                                 "started" % folder)
    return found


# "*.pem" would also match the public certificate lists inside pip and others, which stops package
# installs. Sandbox rules use these instead; other private keys are found by their contents.
SANDBOX_NAMES = tuple(n for n in paths.SECRET_NAMES if n != "*.pem") + \
    ("*key*.pem", "*private*.pem")


def protected_patterns(folder, extra_names):
    found = []
    for name in SANDBOX_NAMES + tuple(extra_names):
        found += [folder + "/" + name, folder + "/**/" + name]
    for name in sorted(paths.SECRET_DIRS | paths.APP_DIRS):
        found += [folder + "/" + name, folder + "/**/" + name, folder + "/**/" + name + "/**"]
    return found


def hosts(policy):
    """(web hosts, local ports, may listen locally) from the approved domains and destinations."""
    web, ports, listen = list(ANTHROPIC), [], False
    entries = policy["domains"] + policy["destinations"]
    base_url = os.environ.get("ANTHROPIC_BASE_URL")
    if base_url:
        parsed = urllib.parse.urlsplit(base_url)
        local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
        entries = entries + ["localhost:%d" % parsed.port if local and parsed.port
                             else parsed.hostname or ""]
    for entry in entries:
        name, _, port = entry.partition(":")
        if name in ("localhost", "127.0.0.1"):
            if port.isdigit():
                ports.append(int(port))
            else:
                listen = True
        elif not port and "." in name and "/" not in name:
            web.append(name)
    return sorted(set(web)), sorted(set(ports)), listen


def sandbox_config(ctx, policy, session_id, runtime_read, runtime_write, extra_read=()):
    allowed = grants(ctx, policy, session_id)
    roots = [p for p, _, _ in allowed] + list(runtime_write) + [ctx.base]
    for root in roots:
        if any(c in root for c in "*?[]{}"):
            raise Denied("the sandbox reads *?[]{} as wildcards; rename: " + root)

    folders = [p for p, kind, _ in allowed if kind == "folder"]
    deny_read = ["/Users", "/home", "/root", "/Volumes", "/mnt", "/media", "/srv",
                 "/private/tmp", "/private/var/folders", "/tmp", ctx.home]
    protected, exact = [], []
    for folder in folders:
        protected += protected_patterns(folder, policy["blocked"]["names"])
    exact += [p for p, kind, _ in allowed if kind == "file"]
    linked = [f for f in files_to_block(folders) if f not in exact]
    blocked = policy["blocked"]["paths"]

    allow_read = [p for p, _, _ in allowed] + list(runtime_read) + list(runtime_write) + \
        list(extra_read)
    allow_write = [p for p, _, access in allowed if access == "write"] + list(runtime_write)
    web, ports, listen = hosts(policy)
    return {
        "network": {"allowedDomains": web, "deniedDomains": [], "strictAllowlist": True,
                    "allowLocalPorts": ports, "allowLocalBinding": listen},
        "filesystem": {
            "denyRead": deny_read + protected + linked + blocked,
            "allowRead": sorted(set(allow_read + exact)),
            "allowWrite": sorted(set(allow_write)),
            "denyWrite": protected + linked + blocked + [ctx.policy_dir],
        },
        "allowPty": True,
    }


def view_of(policy, session_id):
    """The part of the policy one session may see: no other project's paths."""
    session = policy["sessions"][session_id]
    workspace = session["workspace"]
    view = dict(policy)
    view["workspaces"] = [w for w in policy["workspaces"] if w == workspace]
    view["sessions"] = {session_id: session}
    view["approvals"] = [
        a for a in policy["approvals"]
        if a["owner"] == (session_id if a["scope"] == "session" else workspace)]
    return view


def write_json(path, value):
    with open(path + ".new", "w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2)
    os.replace(path + ".new", path)


class Watcher(threading.Thread):
    """Outside the sandbox: keeps the session's view current and records its refusals."""

    def __init__(self, ctx, session_id, view, pipe):
        super().__init__(daemon=True)
        self.ctx, self.session_id, self.view = ctx, session_id, view
        self.stop = threading.Event()
        self.pipe = os.open(pipe, os.O_RDWR | os.O_NONBLOCK)
        self.seen = None

    def refresh(self):
        try:
            stamp = os.stat(self.ctx.policy_file).st_mtime_ns
        except OSError:
            stamp = 0
        if stamp == self.seen:
            return
        self.seen = stamp
        target = os.path.join(self.view, "workspace-only.json")
        try:
            write_json(target, view_of(core.load(self.ctx), self.session_id))
        except (Denied, KeyError, OSError):
            with contextlib.suppress(OSError):
                os.unlink(target)  # no view means the hook refuses everything

    def drain(self):
        ready, _, _ = select.select([self.pipe], [], [], 0.2)
        if not ready:
            return
        with contextlib.suppress(OSError):
            for line in os.read(self.pipe, 65536).decode("utf-8", "replace").splitlines():
                with contextlib.suppress(ValueError, TypeError, AttributeError):
                    record = json.loads(line)
                    core.log(self.ctx, "sandbox:" + str(record.get("event"))[:40],
                             str(record.get("path"))[:200], "denied",
                             str(record.get("reason"))[:200], self.session_id)

    def run(self):
        while not self.stop.is_set():
            self.refresh()
            self.drain()
        self.drain()


def copy_program(target):
    """A copy the assistant cannot edit, even when its workspace holds this program's source."""
    shutil.rmtree(target, ignore_errors=True)
    for name in ("workspace_only", "bin", "skills"):
        shutil.copytree(os.path.join(CODE, name), os.path.join(target, name),
                        ignore=shutil.ignore_patterns("__pycache__"))


def hook_command(app, arguments):
    script = os.path.join(app, "bin", "workspace-only-hook")
    return {"type": "command", "command": os.path.realpath(sys.executable),
            "args": ["-I", "-B", script] + arguments, "onFailure": "block", "timeout": 30}


def prepare(ctx, session_id, extra_environment=()):
    """Create everything one protected session needs. Returns (srt settings, env, claude args)."""
    if paths.IS_WINDOWS:
        raise Denied("native Windows: NOT PROTECTED. Run this inside WSL2")
    policy = core.load(ctx)
    session = policy["sessions"][session_id]
    workspace = session["workspace"]
    if workspace not in policy["workspaces"]:
        raise Denied("this session's workspace has been revoked")

    # One per project: Claude Code keeps transcripts and prompt history here.
    project = hashlib.sha256(workspace.encode("utf-8")).hexdigest()[:12]
    home = os.path.join(ctx.base, "homes", "claude-code-" + project)
    config = os.path.join(home, "config")
    core.make_private_dir(config)
    temporary = "/tmp/wo-%s" % session_id
    temporary = os.path.realpath(temporary)
    core.make_private_dir(temporary)

    view = os.path.join(ctx.policy_dir, "view-" + session_id)
    core.make_private_dir(view)
    write_json(os.path.join(view, "workspace-only.json"), view_of(policy, session_id))
    pipe = os.path.join(view, "log.pipe")
    if not os.path.exists(pipe):
        os.mkfifo(pipe, 0o600)

    app = os.path.join(view, "app")
    copy_program(app)
    hook = hook_command(app, ["--state", ctx.base, "--view", view, "--session", session_id,
                         "--contained", "--log-pipe", pipe, "--own-config", config])
    hooks_file = os.path.join(view, "claude-settings.json")
    write_json(hooks_file, {
        "disableAllHooks": False,
        "hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]},
    })
    skills = os.path.join(config, "skills", "workspace-only")
    core.make_private_dir(skills)
    shutil.copyfile(os.path.join(app, "skills", "workspace-only", "SKILL.md"),
                    os.path.join(skills, "SKILL.md"))

    claude = os.path.realpath(find("claude", [os.path.join(ctx.home, ".local", "bin", "claude")]))
    programs = [claude, os.path.realpath(sys.base_prefix), os.path.realpath(sys.executable)]
    path = ["/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin", os.path.dirname(claude)]
    node = node_folder(ctx)
    if node:
        programs.append(node)
        path.insert(0, os.path.join(node, "bin"))

    environment = {k: os.environ[k] for k in PASS_THROUGH if k in os.environ}
    environment.update({
        "PATH": os.pathsep.join(path), "HOME": home, "CLAUDE_CONFIG_DIR": config,
        "TMPDIR": temporary, "CLAUDE_CODE_TMPDIR": temporary, "SHELL": "/bin/bash",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1",
        "xcrun_nocache": "1", "WORKSPACE_ONLY_SESSION": session_id,
    })
    environment.update(dict(extra_environment))

    view_files = [os.path.join(view, "workspace-only.json"), hooks_file]
    config_data = sandbox_config(
        ctx, policy, session_id,
        runtime_read=programs + [app],
        runtime_write=[home, temporary], extra_read=view_files)
    # The hook writes refusals into this pipe. It may not read them, or remove the pipe.
    config_data["filesystem"]["allowWrite"].append(pipe)
    config_data["filesystem"]["denyWrite"].remove(ctx.policy_dir)
    config_data["filesystem"]["denyWrite"] += view_files + [
        app, ctx.policy_file, ctx.log_file, os.path.join(view, "srt.json")]
    srt_file = os.path.join(view, "srt.json")
    write_json(srt_file, config_data)

    arguments = [claude, "--settings", hooks_file, "--strict-mcp-config",
                 "--add-dir", ctx.session_dir(session_id)]
    return srt_file, environment, arguments, view, pipe


@contextlib.contextmanager
def running(ctx, session_id, view):
    """Mark a session as running, with the access it started with (see stale_sessions)."""
    import fcntl

    with open(os.path.join(view, "running"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        write_json(os.path.join(view, "launched.json"),
                   grants(ctx, core.load(ctx), session_id))
        yield


def run(ctx, directory=None, arguments=(), extra_environment=(), **process):
    """Start Claude Code inside the sandbox in a new session. Returns its exit code."""
    srt = find("srt", [os.path.join(ctx.home, ".local", "node", "bin", "srt")])
    directory = os.path.realpath(directory or os.getcwd())
    session_id = core.new_session(ctx, directory)
    srt_file, environment, claude, view, pipe = prepare(ctx, session_id, extra_environment)
    node_bin = os.path.dirname(srt)
    outer = dict(environment)
    outer["PATH"] = node_bin + os.pathsep + outer["PATH"]

    sys.stderr.write("workspace-only: protected session %s\n  session folder: %s\n" %
                     (session_id, ctx.session_dir(session_id)))
    watcher = Watcher(ctx, session_id, view, pipe)
    watcher.start()
    try:
        command = [srt, "--settings", srt_file, "--"] + claude + list(arguments)
        with running(ctx, session_id, view):
            return subprocess.run(command, cwd=directory, env=outer, **process).returncode
    finally:
        watcher.stop.set()
        watcher.join(5)
        shutil.rmtree(environment["TMPDIR"], ignore_errors=True)  # scratch files only


def stale_sessions(ctx, policy):
    """Running protected sessions that still hold access which has since been removed."""
    found = []
    for session_id in policy["sessions"]:
        view = os.path.join(ctx.policy_dir, "view-" + session_id)
        try:
            import fcntl

            with open(os.path.join(view, "running"), "r+") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    continue  # not running
                except BlockingIOError:
                    pass
            with open(os.path.join(view, "launched.json"), encoding="utf-8") as handle:
                had = {tuple(g) for g in json.load(handle)}
        except (OSError, ImportError, ValueError):
            continue
        if had - set(grants(ctx, policy, session_id)):
            found.append(session_id)
    return found
