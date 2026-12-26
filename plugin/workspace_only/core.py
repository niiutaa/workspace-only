"""The shared policy, the access decision, sessions and the log."""

import collections
import contextlib
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import time

from . import paths
from .paths import Denied

SESSION_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
Decision = collections.namedtuple("Decision", "allowed reason real")


class Context:
    """Where workspace-only keeps its files. Outside every workspace, so the AI cannot edit it."""

    def __init__(self, base=None, home=None, view=None, log_pipe=None):
        self.home = os.path.realpath(home) if home else paths.real_home()
        self.base = os.path.realpath(base or default_base(self.home))
        self.policy_dir = os.path.join(self.base, "policy")
        # A sandboxed session reads a view holding only its own entries (see launch.py).
        self.policy_file = os.path.join(view or self.policy_dir, "workspace-only.json")
        self.log_pipe = log_pipe
        self.log_file = os.path.join(self.policy_dir, "log.jsonl")
        self.sessions_dir = os.path.join(self.base, "sessions")

    def session_dir(self, session_id):
        if not SESSION_ID.match(session_id or ""):
            raise Denied("unknown session")
        return os.path.join(self.sessions_dir, session_id)


def default_base(home):
    if paths.IS_WINDOWS:
        return os.path.join(home, "AppData", "Local", "workspace-only")
    if os.uname().sysname == "Darwin":
        return os.path.join(home, "Library", "Application Support", "workspace-only")
    return os.path.join(home, ".local", "share", "workspace-only")


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def empty_policy():
    return {
        "version": 1,
        "workspaces": [],
        "sessions": {},
        "approvals": [],
        "destinations": [],
        "domains": [],
        "tools": [],
        "blocked": {"names": [], "paths": []},
    }


# ---- what may never be approved -------------------------------------------------------------


def refusal(ctx, real, is_dir):
    """Why this real location may not be approved, or None."""
    if os.path.dirname(real) == real or (is_dir and os.path.ismount(real)):
        return "a whole drive cannot be approved"
    if paths.below(ctx.home, real) is not None:
        return "the home folder, or a folder containing it, cannot be approved"
    if paths.below(real, ctx.base) is not None or paths.below(ctx.base, real) is not None:
        return "this contains or is part of workspace-only's own files"
    if not is_dir:
        return None  # an exact file may be approved even if it is a secret
    names = [paths.fold(n) for n in real.replace("\\", "/").split("/") if n]
    if any(n in paths.SECRET_DIRS for n in names) or (names and names[-1] in paths.APP_DIRS):
        return "a protected folder: approve one exact file instead"
    for relative in paths.SECRET_HOME_PATHS:
        secret = os.path.join(ctx.home, *relative.split("/"))
        if paths.below(real, secret) is not None or paths.below(secret, real) is not None:
            return "this is inside, or contains, a protected location (%s)" % relative
    return None


# ---- loading and saving ---------------------------------------------------------------------


def _no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _expect(condition, what):
    if not condition:
        raise ValueError(what)


def _strings(value, what):
    _expect(isinstance(value, list) and all(isinstance(v, str) and v for v in value), what)


def _absolute(value, what):
    _expect(isinstance(value, str) and os.path.isabs(value) and "\0" not in value, what)


def validate(ctx, policy):
    """Raise ValueError unless the policy is exactly what this version understands."""
    _expect(isinstance(policy, dict) and set(policy) == set(empty_policy()), "wrong set of keys")
    _expect(policy["version"] == 1, "unknown version")

    _strings(policy["workspaces"], "workspaces")
    for workspace in policy["workspaces"]:
        _absolute(workspace, "workspace path")
        if os.path.exists(workspace):
            _expect(not refusal(ctx, workspace, True), "a workspace is not allowed: " + workspace)

    _expect(isinstance(policy["sessions"], dict), "sessions")
    for session_id, session in policy["sessions"].items():
        _expect(SESSION_ID.match(session_id), "session id")
        _expect(isinstance(session, dict) and
                {"workspace", "created"} <= set(session) <= {"workspace", "created", "client"},
                "session")
        _expect(isinstance(session.get("client", ""), str), "session client")
        _absolute(session["workspace"], "session workspace")

    _expect(isinstance(policy["approvals"], list), "approvals")
    for item in policy["approvals"]:
        keys = {"path", "kind", "access", "scope", "owner", "added"}
        _expect(isinstance(item, dict) and set(item) == keys, "approval fields")
        _absolute(item["path"], "approval path")
        _expect(item["kind"] in ("file", "folder"), "approval kind")
        _expect(item["access"] in ("read", "write"), "approval access")
        _expect(item["scope"] in ("session", "project"), "approval scope")
        _expect(isinstance(item["owner"], str), "approval owner")
        if paths.below(item["path"], ctx.base) is not None:
            # The only approvals allowed here are for files the user attached to that session.
            _expect(item["scope"] == "session" and item["kind"] == "file", "approval of own files")
            uploads = os.path.join(ctx.session_dir(item["owner"]), "uploads")
            _expect(paths.below(item["path"], uploads) is not None, "approval of own files")
        elif os.path.exists(item["path"]):
            problem = refusal(ctx, item["path"], item["kind"] == "folder")
            _expect(not problem, "an approval is not allowed: " + item["path"])

    _strings(policy["destinations"], "destinations")
    _strings(policy["domains"], "domains")
    _strings(policy["tools"], "tools")
    blocked = policy["blocked"]
    _expect(isinstance(blocked, dict) and set(blocked) == {"names", "paths"}, "blocked")
    _strings(blocked["names"], "blocked names")
    _strings(blocked["paths"], "blocked paths")
    for entry in blocked["paths"]:
        _absolute(entry, "blocked path")


def load(ctx):
    """The valid policy, or Denied. Nothing is allowed without one."""
    try:
        with open(ctx.policy_file, "rb") as handle:
            if not paths.IS_WINDOWS:
                for info in (os.fstat(handle.fileno()), os.stat(ctx.policy_dir)):
                    _expect(info.st_uid == os.getuid(), "owned by another user")
                    _expect(not info.st_mode & 0o022, "writable by other users")
            policy = json.loads(handle.read().decode("utf-8"), object_pairs_hook=_no_duplicates)
        validate(ctx, policy)
    except FileNotFoundError:
        raise Denied("there is no policy yet (run: workspace-only init <folder>)")
    except Denied:
        raise
    except Exception as error:
        raise Denied("the policy is unreadable or invalid: %s" % error)
    return policy


def make_private_dir(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    if paths.has_link(path):
        raise Denied("a workspace-only folder has been replaced by a link: " + path)


@contextlib.contextmanager
def changing(ctx, create=False):
    """Load the policy, let the caller change it, then validate and replace it atomically."""
    make_private_dir(ctx.base)
    make_private_dir(ctx.policy_dir)
    make_private_dir(ctx.sessions_dir)
    lock = os.path.join(ctx.policy_dir, "lock")
    deadline = time.time() + 5
    while True:
        try:
            os.close(os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            break
        except FileExistsError:
            if time.time() > deadline:
                raise Denied("the policy is locked; if nothing else is running, delete " + lock)
            time.sleep(0.05)
    try:
        missing = create and not os.path.lexists(ctx.policy_file)
        policy = empty_policy() if missing else load(ctx)
        yield policy
        try:
            validate(ctx, policy)
        except ValueError as error:
            raise Denied("that change would make the policy invalid: %s" % error)
        temporary = ctx.policy_file + ".new"
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(policy, out, indent=2)
            out.write("\n")
        os.replace(temporary, ctx.policy_file)
    finally:
        os.unlink(lock)


# ---- log ------------------------------------------------------------------------------------


def log(ctx, event, path, decision, reason="", session=None):
    """Append paths, decisions and times. Never file contents."""
    record = {"time": now(), "event": event, "path": path, "decision": decision,
              "reason": reason, "session": session}
    try:
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        handle = os.open(ctx.log_file, flags, 0o600)
        try:
            os.write(handle, (json.dumps(record) + "\n").encode("utf-8"))
        finally:
            os.close(handle)
    except OSError:
        # A sandboxed caller cannot write the log; it hands the line to the launcher instead.
        # Without one, the decision still stands.
        if ctx.log_pipe:
            with contextlib.suppress(OSError):
                handle = os.open(ctx.log_pipe, os.O_WRONLY | os.O_NONBLOCK)
                try:
                    record["path"], record["reason"] = str(path)[:200], reason[:120]
                    os.write(handle, (json.dumps(record) + "\n").encode("utf-8"))
                finally:
                    os.close(handle)


def read_log(ctx, count=30):
    try:
        with open(ctx.log_file, "r", encoding="utf-8", errors="replace") as handle:
            lines = collections.deque(handle, maxlen=count)
    except FileNotFoundError:
        return []
    records = []
    for line in lines:
        with contextlib.suppress(ValueError):
            records.append(json.loads(line))
    return records


# ---- the access decision --------------------------------------------------------------------


def _grants(ctx, policy, session_id, real):
    """Everything that lets this session reach this location: (origin, access, kind, parts)."""
    session = policy["sessions"][session_id]
    workspace = session["workspace"]
    found = []

    own = ctx.session_dir(session_id)
    parts = None if paths.has_link(own) else paths.below(real, own)
    if parts is not None:
        found.append(("session folder", "write", "folder", parts))
    elif paths.below(real, ctx.base) is not None:
        raise Denied("another session's folder or workspace-only's own files")

    if workspace in policy["workspaces"] and not paths.has_link(workspace):
        parts = paths.below(real, workspace)
        if parts is not None:
            found.append(("workspace", "write", "folder", parts))

    for item in policy["approvals"]:
        if item["scope"] == "session":
            owner = session_id
        else:  # project approvals stop working when the workspace is revoked
            owner = workspace if workspace in policy["workspaces"] else None
        if item["owner"] != owner or paths.has_link(item["path"]):
            continue
        if item["kind"] == "file":
            wanted = paths.identity(item["path"])
            if wanted and wanted == paths.identity(real) and os.path.isfile(real):
                found.append(("approved file", item["access"], "file", []))
        else:
            parts = paths.below(real, item["path"])
            if parts is not None:
                found.append(("approved folder", item["access"], "folder", parts))
    return found


def _decide(ctx, policy, session_id, real, op):
    if paths.below(real, ctx.policy_dir) is not None:
        raise Denied("workspace-only's own files")
    grants = _grants(ctx, policy, session_id, real)
    if not grants:
        raise Denied("outside the workspace, this session's folder and approved paths")

    try:
        info = os.lstat(real)
    except (FileNotFoundError, NotADirectoryError):
        info = None
    if info:
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise Denied("not an ordinary file or folder")
        if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
            raise Denied("this file has a second name (hard link), which could be outside; "
                         "copy it instead")

    deepest = max((parts for _, _, _, parts in grants), key=len)
    protected = paths.secret_name(deepest, policy["blocked"]["names"])
    if protected is None:
        for relative in paths.SECRET_HOME_PATHS:
            if paths.below(real, os.path.join(ctx.home, *relative.split("/"))) is not None:
                protected = relative
                break
    if protected or (op == "write" and paths.write_protected(deepest)):
        # Only an approval of this exact file counts, with the access that approval gave.
        exact = [g for g in grants if g[2] == "file"]
        if not exact:
            if protected:
                raise Denied("'%s' is protected; approve the exact file to use it" % protected)
            raise Denied("git hooks and git config are read-only")
        grants = exact
    if any(paths.below(real, p) is not None for p in policy["blocked"]["paths"]):
        raise Denied("blocked in your policy")

    if op == "write":
        writable = [origin for origin, access, _, _ in grants if access == "write"]
        if not writable:
            raise Denied("approved as read-only")
        if info is None and not {"workspace", "session folder"} & set(writable):
            raise Denied("new files may only be created in the workspace or session folder")
    return grants[0][0]


def check(ctx, session_id, raw, op="read", cwd=None, record=True):
    """May this session read (also list, search) or write (also create, delete) this path?"""
    real = None
    try:
        if op not in ("read", "write"):
            raise Denied("unknown operation")
        policy = load(ctx)
        session = policy["sessions"].get(session_id)
        if session is None:
            raise Denied("unknown session")
        for real in paths.resolve(raw, cwd or session["workspace"], ctx.home):
            origin = _decide(ctx, policy, session_id, real, op)
        return Decision(True, origin, real)
    except Denied as error:
        reason = str(error)
    except Exception as error:  # a check that fails is a denial
        reason = "the check failed (%s)" % type(error).__name__
    if record:
        log(ctx, "check-" + str(op), raw, "denied", reason, session_id)
    return Decision(False, reason, real)


def open_checked(ctx, session_id, raw, write=False, cwd=None):
    """Check a path and return an open file descriptor for exactly what was checked."""
    decision = check(ctx, session_id, raw, "write" if write else "read", cwd)
    if not decision.allowed:
        raise Denied(decision.reason)
    flags = (os.O_WRONLY | os.O_CREAT) if write else os.O_RDONLY
    handle = paths.open_nofollow(decision.real, flags)
    info = os.fstat(handle)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
        os.close(handle)
        raise Denied("the file changed after it was checked")
    return handle


# ---- workspaces and sessions ----------------------------------------------------------------


def _one_real(ctx, raw, cwd):
    reals = paths.resolve(raw, cwd or os.getcwd(), ctx.home)
    if len(reals) != 1:
        raise Denied("this path is ambiguous; give the real location")
    if not os.path.exists(reals[0]):
        raise Denied("no such file or folder")
    return reals[0]


def add_workspace(ctx, raw, cwd=None):
    real = _one_real(ctx, raw, cwd)
    if not os.path.isdir(real):
        raise Denied("a workspace must be a folder")
    problem = refusal(ctx, real, True)
    if problem:
        raise Denied(problem)
    with changing(ctx, create=True) as policy:
        if real not in policy["workspaces"]:
            policy["workspaces"].append(real)
    log(ctx, "workspace", real, "approved")
    return real


def workspace_for(policy, directory):
    """The registered workspace containing this folder (the closest one), or None."""
    matches = []
    for workspace in policy["workspaces"]:
        parts = paths.below(os.path.realpath(directory), workspace)
        if parts is not None:
            matches.append((len(parts), workspace))
    return min(matches)[1] if matches else None


def new_session(ctx, directory=None, client=None):
    with changing(ctx) as policy:
        workspace = workspace_for(policy, directory or os.getcwd())
        if workspace is None:
            raise Denied("this folder is not in a workspace (run: workspace-only init <folder>)")
        session_id = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        folder = ctx.session_dir(session_id)
        os.mkdir(folder, 0o700)
        os.mkdir(os.path.join(folder, "uploads"), 0o700)
        os.mkdir(os.path.join(folder, "created"), 0o700)
        policy["sessions"][session_id] = {"workspace": workspace, "created": now()}
        if client:
            policy["sessions"][session_id]["client"] = client
    return session_id


def current_session(ctx, policy, session_id=None, directory=None):
    """The named session, or the newest one for the workspace containing this folder."""
    if session_id:
        if session_id not in policy["sessions"]:
            raise Denied("unknown session")
        return session_id
    workspace = workspace_for(policy, directory or os.getcwd())
    candidates = [i for i, s in policy["sessions"].items() if s["workspace"] == workspace]
    if not candidates and len(policy["sessions"]) == 1:
        candidates = list(policy["sessions"])
    if not candidates:
        raise Denied("no session here (run: workspace-only session new)")
    return max(candidates, key=lambda i: (policy["sessions"][i]["created"], i))


def session_contents(ctx, session_id):
    """(relative path, size) for everything in a session folder. Links are not followed."""
    folder = ctx.session_dir(session_id)
    found = []
    for root, directories, files in os.walk(folder, followlinks=False):
        links = [d for d in directories if os.path.islink(os.path.join(root, d))]
        for name in files + links:
            full = os.path.join(root, name)
            found.append((os.path.relpath(full, folder), os.lstat(full).st_size))
    return sorted(found)


def delete_session(ctx, session_id):
    """Remove a session folder. The caller must have shown its contents and asked first."""
    with changing(ctx) as policy:
        if session_id not in policy["sessions"]:
            raise Denied("unknown session")
        folder = ctx.session_dir(session_id)
        if paths.has_link(folder):
            raise Denied("the session folder has been replaced by a link; nothing was deleted")
        if os.path.isdir(folder):
            shutil.rmtree(folder)
        del policy["sessions"][session_id]
        policy["approvals"] = [a for a in policy["approvals"]
                               if not (a["scope"] == "session" and a["owner"] == session_id)]
    log(ctx, "session-delete", folder, "approved", session=session_id)


# ---- approving and revoking -----------------------------------------------------------------


def allow(ctx, session_id, raw, write=False, project=False, cwd=None):
    real = _one_real(ctx, raw, cwd)
    info = os.lstat(real)
    is_dir = stat.S_ISDIR(info.st_mode)
    if not is_dir and not stat.S_ISREG(info.st_mode):
        raise Denied("not an ordinary file or folder")
    if not is_dir and info.st_nlink > 1:
        raise Denied("this file has a second name (hard link); copy it and approve the copy")
    problem = refusal(ctx, real, is_dir)
    if problem:
        raise Denied(problem)
    with changing(ctx) as policy:
        if session_id not in policy["sessions"]:
            raise Denied("unknown session")
        scope = "project" if project else "session"
        owner = policy["sessions"][session_id]["workspace"] if project else session_id
        policy["approvals"] = [
            a for a in policy["approvals"]
            if not (a["path"] == real and a["scope"] == scope and a["owner"] == owner)
        ]
        policy["approvals"].append({
            "path": real, "kind": "folder" if is_dir else "file",
            "access": "write" if write else "read",
            "scope": scope, "owner": owner, "added": now(),
        })
    log(ctx, "allow", real, "approved", "%s, %s" % ("write" if write else "read", scope),
        session_id)
    return real


def revoke(ctx, raw, cwd=None):
    """Remove every approval of exactly this path, in every session. Takes effect at once."""
    reals = paths.resolve(raw, cwd or os.getcwd(), ctx.home)

    def matches(stored):
        wanted = paths.identity(stored)
        return any(stored == r or (wanted and wanted == paths.identity(r)) for r in reals)

    with changing(ctx) as policy:
        before = len(policy["approvals"]) + len(policy["workspaces"])
        policy["approvals"] = [a for a in policy["approvals"] if not matches(a["path"])]
        policy["workspaces"] = [w for w in policy["workspaces"] if not matches(w)]
        removed = before - len(policy["approvals"]) - len(policy["workspaces"])
    log(ctx, "revoke", reals[0], "revoked" if removed else "nothing to revoke")
    return removed


def change_list(ctx, key, value, add):
    """Add or remove an upload destination, a network domain or a tool."""
    with changing(ctx) as policy:
        present = value in policy[key]
        if add and not present:
            policy[key].append(value)
        if not add and present:
            policy[key].remove(value)
    log(ctx, "allow" if add else "revoke", value, "approved" if add else "revoked", key)
    return present


# ---- attachments and uploads ----------------------------------------------------------------


def _copy_file(source, target):
    """Copy one ordinary file to a new name, following no links."""
    reader = paths.open_nofollow(source, os.O_RDONLY)
    with os.fdopen(reader, "rb") as incoming:
        info = os.fstat(incoming.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise Denied("not an ordinary file, or it has a second name (hard link)")
        writer = paths.open_nofollow(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        with os.fdopen(writer, "wb") as outgoing:
            shutil.copyfileobj(incoming, outgoing)


def _copy_tree(source, target, extra):
    copied, skipped = [], []
    os.mkdir(target, 0o700)
    for root, directories, files in os.walk(source, followlinks=False):
        inner = os.path.relpath(root, source)
        into = os.path.normpath(os.path.join(target, inner))
        for name in list(directories):
            full = os.path.join(root, name)
            if paths.has_link(full) or paths.secret_name([name], extra):
                directories.remove(name)
                skipped.append(full)
            else:
                os.mkdir(os.path.join(into, name), 0o700)
        for name in files:
            full = os.path.join(root, name)
            try:
                if paths.secret_name([name], extra):
                    raise Denied("protected")
                _copy_file(full, os.path.join(into, name))
                copied.append(os.path.normpath(os.path.join(inner, name)))
            except (Denied, OSError):
                skipped.append(full)
    return copied, skipped


def _free_name(folder, name):
    stem, ending = os.path.splitext(name)
    candidate, number = name, 1
    while os.path.lexists(os.path.join(folder, candidate)):
        number += 1
        candidate = "%s-%d%s" % (stem, number, ending)
    return candidate


def attach(ctx, session_id, raw, cwd=None):
    """Copy a file or folder into the session's uploads/. Returns (copied, skipped)."""
    source = _one_real(ctx, raw, cwd)
    if paths.below(source, ctx.base) is not None:
        raise Denied("workspace-only's own files cannot be attached")
    is_folder = os.path.isdir(source)
    if is_folder:
        problem = refusal(ctx, source, True)
        if problem:
            raise Denied(problem)
    elif not os.path.isfile(source):
        raise Denied("not an ordinary file or folder")
    with changing(ctx) as policy:
        if session_id not in policy["sessions"]:
            raise Denied("unknown session")
        uploads = os.path.join(ctx.session_dir(session_id), "uploads")
        if paths.has_link(uploads) or not os.path.isdir(uploads):
            raise Denied("uploads/ has been removed or replaced by a link")
        name = _free_name(uploads, os.path.basename(source))
        target = os.path.join(uploads, name)
        extra = policy["blocked"]["names"]
        # The AI can write in uploads/ while we copy, so build the copy where it cannot.
        staging = tempfile.mkdtemp(prefix="staging-", dir=ctx.policy_dir)
        try:
            staged = os.path.join(staging, name)
            if is_folder:
                inside, skipped = _copy_tree(source, staged, extra)
                copied = [os.path.join(target, i) for i in inside]
            else:
                _copy_file(source, staged)
                copied, skipped = [target], []
            paths.move_into(staged, uploads, name)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        if not is_folder and paths.secret_name([name], extra):
            # Attaching one exact file is the user's approval of that file.
            policy["approvals"].append({
                "path": target, "kind": "file", "access": "write",
                "scope": "session", "owner": session_id, "added": now(),
            })
    log(ctx, "attach", source, "approved", "%d copied, %d skipped" % (len(copied), len(skipped)),
        session_id)
    return copied, skipped


def upload_check(ctx, session_id, destination, files, cwd=None):
    """What would be sent, and whether it may be. Uploading needs every row to pass."""
    policy = load(ctx)
    approved = destination in policy["destinations"]
    rows = []
    for raw in files:
        decision = check(ctx, session_id, raw, "read", cwd)
        is_file = decision.allowed and os.path.isfile(decision.real)
        size = os.path.getsize(decision.real) if is_file else None
        reason = decision.reason if not decision.allowed or is_file else "not a file"
        rows.append((raw, size, bool(is_file), reason))
        verdict = "may send" if approved and is_file else "denied"
        log(ctx, "upload-check", raw, verdict, "to " + destination, session_id)
    return approved and bool(rows) and all(r[2] for r in rows), approved, rows
