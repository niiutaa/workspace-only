"""Path rules: where a path really points, and whether it is inside a folder.

Containment is decided by filesystem identity (device + file number), not by comparing text.
That covers upper/lower case, Unicode forms, separators and Windows short names, and it cannot
confuse /work/app with /work/app-private.
"""

import fnmatch
import ntpath
import os
import stat
import unicodedata

IS_WINDOWS = os.name == "nt"

# Windows symlinks and junctions. Cloud placeholders are reparse points too, but are not links.
_LINK_TAGS = {0xA000000C, 0xA0000003}

# Folders whose contents are secrets.
SECRET_DIRS = {".ssh", ".aws", ".gnupg", ".azure", ".kube", ".password-store"}

# Settings folders and files of AI apps.
APP_DIRS = {".claude", ".codex"}

SECRET_NAMES = (
    ".env", ".env.*", "*.env",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.ppk",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*",
    "*.kdbx", "*.keychain", "*.keychain-db",
    ".netrc", "_netrc", ".git-credentials", ".npmrc", ".pypirc",
    "credentials.json", "client_secret*.json", "service-account*.json",
    ".mcp.json", ".claude.json",
)

# Readable, but the AI may not change them: git runs these outside any sandbox.
WRITE_PROTECTED = ((".git", "hooks"), (".git", "config"))

# Relative to the home folder. Entries for other systems simply do not exist and are ignored.
SECRET_HOME_PATHS = (
    ".ssh", ".aws", ".gnupg", ".azure", ".kube", ".docker", ".password-store",
    ".netrc", ".git-credentials", ".npmrc", ".pypirc", ".vault-token",
    ".config/gcloud", ".config/gh", ".local/share/keyrings",
    ".claude", ".claude.json", ".codex",
    ".config/Claude", ".config/google-chrome", ".config/chromium",
    ".config/BraveSoftware", ".config/microsoft-edge", ".mozilla",
    "Library/Keychains", "Library/Cookies", "Library/Safari",
    "Library/Application Support/Google/Chrome",
    "Library/Application Support/Firefox",
    "Library/Application Support/BraveSoftware",
    "Library/Application Support/Microsoft Edge",
    "Library/Application Support/Claude",
    "Library/Application Support/Codex",
    "Library/Application Support/com.openai.chat",
    "AppData/Local/Google/Chrome/User Data",
    "AppData/Local/Microsoft/Edge/User Data",
    "AppData/Local/BraveSoftware",
    "AppData/Roaming/Mozilla",
    "AppData/Roaming/Claude",
    "AppData/Roaming/Microsoft/Credentials",
    "AppData/Local/Microsoft/Credentials",
    "AppData/Roaming/Microsoft/Protect",
)


class Denied(Exception):
    """Raised for every reason to refuse access."""


def real_home():
    """The account's home folder. Not taken from $HOME, which a project could override."""
    if IS_WINDOWS:
        return os.path.realpath(os.path.expanduser("~"))
    import pwd

    return os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)


def fold(name):
    return unicodedata.normalize("NFC", name).casefold()


def is_network_path(path, windows=IS_WINDOWS):
    if windows:
        return path.replace("\\", "/").startswith("//")
    return path in ("/net", "/Network") or path.startswith(("/net/", "/Network/"))


def windows_name_problem(path):
    """Names Windows silently rewrites, so the checked name differs from the opened one."""
    _, rest = ntpath.splitdrive(path)
    for part in rest.replace("/", "\\").split("\\"):
        if part in ("", ".", ".."):
            continue
        if ":" in part:
            return "alternate data streams are not allowed"
        if part != part.rstrip(". "):
            return "names ending in a dot or space are not allowed"
    return None


def has_link(path):
    """True if any part of an absolute path is a symlink or junction, or cannot be inspected."""
    current = path
    while True:
        try:
            info = os.lstat(current)
        except (FileNotFoundError, NotADirectoryError):
            pass
        except (OSError, ValueError):
            return True
        else:
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) in _LINK_TAGS:
                return True
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent


def resolve(raw, cwd, home):
    """Every real location a path could mean. All of them must be allowed.

    The operating system applies ".." after following links; some programs remove it from the
    text first. Both readings are returned.
    """
    if not isinstance(raw, str) or not raw or "\0" in raw:
        raise Denied("empty or invalid path")
    if raw == "~" or raw.startswith(("~/", "~" + os.sep)):
        raw = home + raw[1:]
    elif raw.startswith("~"):
        raise Denied("another user's home folder")
    if is_network_path(raw):
        raise Denied("network paths are not allowed")
    if IS_WINDOWS and windows_name_problem(raw):
        raise Denied(windows_name_problem(raw))
    if not os.path.isabs(raw):
        raw = os.path.join(cwd, raw)

    results = []
    for candidate in (raw, os.path.normpath(raw)):
        real = os.path.realpath(candidate)
        if is_network_path(real):
            raise Denied("network paths are not allowed")
        try:
            os.lstat(real)
        except PermissionError:  # a sandboxed caller: the system already refuses it
            raise Denied("outside what this session can reach")
        except OSError:
            pass
        if has_link(real):
            raise Denied("a link in this path cannot be followed safely")
        if real not in results:
            results.append(real)
    return results


def identity(path):
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return None
    if info.st_ino == 0:  # the filesystem gives no file numbers: cannot compare
        return None
    return (info.st_dev, info.st_ino)


def below(real, root):
    """Names leading from root down to real ([] if they are the same), or None if outside."""
    wanted = identity(root)
    if wanted is None:
        return None
    parts = []
    current = real
    while True:
        if identity(current) == wanted:
            return parts
        parent = os.path.dirname(current)
        if parent == current:
            return None
        parts.insert(0, os.path.basename(current))
        current = parent


def secret_name(parts, extra=()):
    """The first name in parts that marks a secret or an AI app's settings, or None."""
    patterns = tuple(fold(p) for p in SECRET_NAMES + tuple(extra))
    for part in parts:
        name = fold(part)
        if name in SECRET_DIRS or name in APP_DIRS:
            return part
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns):
            return part
    return None


def write_protected(parts):
    names = [fold(p) for p in parts]
    for first, second in WRITE_PROTECTED:
        for i in range(len(names) - 1):
            if names[i] == first and names[i + 1] == second:
                return True
    return False


def move_into(source, folder, name):
    """Move source to folder/name without following a link that replaced the folder."""
    if IS_WINDOWS:
        if has_link(folder):
            raise Denied("the folder was replaced by a link")
        os.rename(source, os.path.join(folder, name))
        return
    handle = open_nofollow(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.rename(source, name, dst_dir_fd=handle)
    finally:
        os.close(handle)


def make_parents(real):
    """Create the missing folders above an already-resolved path, never through a link."""
    folder = os.path.dirname(real)
    if IS_WINDOWS:
        if has_link(folder):
            raise Denied("the path changed after it was checked")
        os.makedirs(folder, exist_ok=True)
        return
    directory = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW
    handle = os.open("/", directory)
    try:
        for name in [n for n in folder.split("/") if n]:
            try:
                step = os.open(name, directory, dir_fd=handle)
            except FileNotFoundError:
                os.mkdir(name, 0o755, dir_fd=handle)
                step = os.open(name, directory, dir_fd=handle)
            os.close(handle)
            handle = step
    except OSError as error:
        raise Denied("cannot create the folder safely (%s)" % error.strerror)
    finally:
        os.close(handle)


def open_nofollow(real, flags, mode=0o600):
    """Open an already-resolved absolute path, refusing any link swapped in since the check.

    Windows has no way to do this from Python, so there it re-checks instead (a known gap).
    """
    if IS_WINDOWS:
        if has_link(real):
            raise Denied("the path changed after it was checked")
        return os.open(real, flags | getattr(os, "O_BINARY", 0), mode)

    directory = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW
    names = [n for n in real.split("/") if n]
    handle = os.open("/", directory)
    try:
        for name in names[:-1]:
            step = os.open(name, directory, dir_fd=handle)
            os.close(handle)
            handle = step
        last = names[-1] if names else "."
        return os.open(last, flags | os.O_NOFOLLOW | os.O_NONBLOCK, mode, dir_fd=handle)
    except OSError as error:
        raise Denied("cannot open safely (%s)" % error.strerror)
    finally:
        os.close(handle)
