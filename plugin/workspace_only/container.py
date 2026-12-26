"""Run a tool that has no sandbox of its own inside a Docker or Podman container.

Only what the policy allows is mounted. Protected files inside those folders are covered with an
empty file. The network is off unless you turn it on; a container cannot limit it to some hosts.
"""

import contextlib
import fnmatch
import os
import shutil
import stat
import subprocess
import sys

from . import core, launch, paths
from .paths import Denied

MAX_COVERED = 1000


def find_runtime():
    for name in ("docker", "podman"):
        program = shutil.which(name)
        if not program:
            continue
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            if subprocess.run([program, "info"], capture_output=True, timeout=30).returncode == 0:
                return program
    raise Denied("no working Docker or Podman: NOT PROTECTED. Nothing was started")


def protected_inside(folder, extra_names, blocked):
    """(files, folders) under a mounted folder that must be covered, and ones made read-only."""
    patterns = [paths.fold(p) for p in launch.SANDBOX_NAMES + tuple(extra_names)]
    secret_folders = paths.SECRET_DIRS | paths.APP_DIRS
    files, folders, read_only = [], [], []
    special = set(launch.files_to_block([folder]))
    for root, directories, names in os.walk(folder, followlinks=False):
        for name in list(directories):
            full = os.path.join(root, name)
            if os.path.islink(full):
                continue  # inside the container a link can only reach the container's files
            if paths.fold(name) in secret_folders or full in blocked:
                folders.append(full)
                directories.remove(name)
            elif name == "hooks" and os.path.basename(root) == ".git":
                read_only.append(full)
                directories.remove(name)
        for name in names:
            full = os.path.join(root, name)
            with contextlib.suppress(OSError):
                if not stat.S_ISREG(os.lstat(full).st_mode):
                    continue
            if (full in special or full in blocked or
                    any(fnmatch.fnmatchcase(paths.fold(name), p) for p in patterns)):
                files.append(full)
            elif name == "config" and os.path.basename(root) == ".git":
                read_only.append(full)
    return files, folders, read_only


def mounts(ctx, policy, session_id):
    """[("bind", source, target, read_only) or ("tmpfs", None, target, False)]."""
    empty = os.path.join(ctx.base, "empty")
    if not os.path.exists(empty):
        os.close(os.open(empty, os.O_WRONLY | os.O_CREAT, 0o400))
    workspace = policy["sessions"][session_id]["workspace"]
    session = ctx.session_dir(session_id)
    granted = launch.grants(ctx, policy, session_id)
    approved_files = {p for p, kind, _ in granted if kind == "file"}
    blocked = set(policy["blocked"]["paths"])
    found, covered, number = [], [], 0
    for path, kind, access in granted:
        if path == session:
            target = "/session"
        elif path == workspace:
            target = "/work"
        else:
            number += 1
            target = "/approved/%d/%s" % (number, os.path.basename(path))
        if kind == "file" and os.lstat(path).st_nlink > 1:
            continue
        found.append(("bind", path, target, access != "write"))
        if kind != "folder":
            continue
        files, folders, read_only = protected_inside(path, policy["blocked"]["names"], blocked)
        inside = lambda full: target + "/" + os.path.relpath(full, path).replace(os.sep, "/")
        covered += [("bind", empty, inside(f), True) for f in files if f not in approved_files]
        covered += [("tmpfs", None, inside(f), False) for f in folders]
        covered += [("bind", f, inside(f), True) for f in read_only]
    if len(covered) > MAX_COVERED:
        raise Denied("too many protected files to cover (%d); use a smaller workspace"
                     % len(covered))
    return found + covered


def mount_argument(kind, source, target, read_only):
    for text in (source or "", target):
        if any(c in text for c in ",\n\""):
            raise Denied("a container cannot mount a path with a comma or quote: " + text)
    if kind == "tmpfs":
        return "type=tmpfs,target=%s" % target
    return "type=bind,source=%s,target=%s%s" % (source, target, ",readonly" if read_only else "")


def build_command(ctx, session_id, runtime, image, command, network=False, variables=(),
                  terminal=False):
    if image.startswith("-"):
        raise Denied("that is not an image name")
    for name in variables:
        if not name.replace("_", "a").isalnum():
            raise Denied("--env takes the name of one variable, not a value")
    result = [runtime, "run", "--rm", "--interactive"] + (["--tty"] if terminal else [])
    result += ["--network", "bridge" if network else "none", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges", "--read-only", "--tmpfs", "/tmp",
               "--env", "HOME=/tmp", "--workdir", "/work"]
    if not paths.IS_WINDOWS:
        result += ["--user", "%d:%d" % (os.getuid(), os.getgid())]
    for name in variables:
        result += ["--env", name]
    for mount in mounts(ctx, core.load(ctx), session_id):
        result += ["--mount", mount_argument(*mount)]
    return result + [image] + list(command)


def run(ctx, image, command, directory=None, network=False, variables=()):
    """Start the container for a new session. Returns its exit code."""
    runtime = find_runtime()
    session_id = core.new_session(ctx, directory or os.getcwd(), "container")
    argv = build_command(ctx, session_id, runtime, image, command, network, variables,
                         sys.stdin.isatty() and sys.stdout.isatty())
    sys.stderr.write("workspace-only: container session %s (network %s)\n"
                     % (session_id, "OPEN" if network else "off"))
    sys.stderr.flush()
    if paths.IS_WINDOWS:
        return subprocess.run(argv).returncode
    view = os.path.join(ctx.policy_dir, "view-" + session_id)
    core.make_private_dir(view)
    with launch.running(ctx, session_id, view):
        return subprocess.run(argv).returncode
