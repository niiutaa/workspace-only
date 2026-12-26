"""Builds one package per app. Only the files listed here go in, so nothing else can slip in."""

import fnmatch
import json
import os
import stat
import zipfile

from . import __version__
from .paths import Denied

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# the app skill has its own folder, next to the plugin's
APP_SKILL = "../skill/workspace-only/SKILL.md"
DOCS = ("LICENSE", "README.md", "SECURITY.md", "APPS.md")
PROGRAM = ("bin/workspace-only", "bin/workspace-only-hook", "bin/workspace-only.cmd",
           "workspace_only/*.py")
SKILL = ("skills/workspace-only/SKILL.md",)
# Not the name of the Claude Code plugin: a plugin added to a claude.ai account is also synced
# into Claude Code, and the two must not be taken for each other.
APP_PLUGIN = {
    "name": "workspace-only-app",
    "version": __version__,
    "author": {"name": "Nikita"},
    "license": "UNLICENSED",
    "description": "Asks Claude in chat and Cowork to keep to the files you gave it. Guidance "
                   "only: it enforces nothing.",
}

# name: (files copied as they are, {path in the package: source file or text}, what to do with it)
PACKAGES = {
    "claude-app": (
        (), {".claude-plugin/plugin.json": APP_PLUGIN,
             "skills/workspace-only/SKILL.md": APP_SKILL, "LICENSE": "LICENSE"},
        "Claude app: Plugins > Add > Upload plugin. Guidance only; see APPS.md."),
    "chatgpt-app": (
        (), {"workspace-only/SKILL.md": APP_SKILL, "workspace-only/LICENSE": "LICENSE"},
        "ChatGPT (or an older Claude layout): Skills > Add > upload. Guidance only; see APPS.md."),
    "claude-code": (
        PROGRAM + SKILL + DOCS + (".claude-plugin/plugin.json",
                                  ".claude-plugin/marketplace.json", "hooks/hooks.json"), {},
        "Claude Code: unzip, then `bin/workspace-only install claude-code`."),
    "codex": (
        PROGRAM + SKILL + DOCS + (".codex-plugin/plugin.json",
                                  ".agents/plugins/marketplace.json"), {},
        "Codex: unzip, then `bin/workspace-only install codex`."),
    "other-tools": (
        PROGRAM + SKILL + DOCS + ("instructions/AGENTS.md",), {},
        "Other AI tools: unzip, then `bin/workspace-only mcp-config` or `container`."),
}


def _source(name):
    """A listed file as bytes. Links are refused: they could pull in a file from anywhere."""
    path = ROOT
    for part in name.split("/"):
        path = os.path.join(path, part)
        if os.path.islink(path):
            raise Denied("will not package a link: " + path)
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise Denied("will not package a linked or special file: " + path)
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        raise Denied("missing %s (packages are built from the source folder)" % name) from None


def _expand(pattern):
    if "*" not in pattern:
        return [pattern]
    folder, wanted = pattern.rsplit("/", 1)
    try:
        names = os.listdir(os.path.join(ROOT, folder))
    except FileNotFoundError:
        raise Denied("missing the %s folder" % folder) from None
    return ["%s/%s" % (folder, n) for n in sorted(names) if fnmatch.fnmatchcase(n, wanted)]


def contents(name):
    copied, placed, _ = PACKAGES[name]
    files = {path: _source(path) for pattern in copied for path in _expand(pattern)}
    for path, source in placed.items():
        files[path] = (json.dumps(source, indent=2) + "\n").encode() \
            if isinstance(source, dict) else _source(source)
    return files


def build(out):
    """Write every package into `out`. Returns (path, number of files, what to do with it)."""
    everything = [(name, contents(name)) for name in PACKAGES]  # fail before writing anything
    os.makedirs(out, exist_ok=True)
    built = []
    for name, files in everything:
        target = os.path.join(out, "workspace-only-%s.zip" % name)
        if os.path.islink(target):
            raise Denied("will not write through a link: " + target)
        with zipfile.ZipFile(target, "w") as archive:
            for path in sorted(files):
                entry = zipfile.ZipInfo(path, date_time=(2026, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.create_system = 3  # keep the Unix permissions below
                mode = 0o755 if path.startswith("bin/") else 0o644
                entry.external_attr = (stat.S_IFREG | mode) << 16
                archive.writestr(entry, files[path])
        built.append((target, len(files), PACKAGES[name][2]))
    return built
