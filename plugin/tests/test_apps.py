"""The per-app packages and what `status` says about the Claude and ChatGPT apps.

Nothing here runs the real Claude or ChatGPT app: whether they accept and obey the skill is NOT
TESTED. The packages' format is checked, and their skill is loaded by the real Claude Code and
Codex engines.
"""

import contextlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import unittest
import zipfile
from unittest import mock

from fake_api import TEST_KEY, FakeApi
from support import ROOT, Sandbox
from test_claude_sandbox import CLAUDE, Computer, put
from test_codex import CODEX, RealCodex

from workspace_only import cli, core, package

UNZIP = shutil.which("unzip")
PROGRAM = sorted(["bin/workspace-only", "bin/workspace-only-hook", "bin/workspace-only.cmd"] + [
    "workspace_only/" + n for n in os.listdir(os.path.join(ROOT, "workspace_only"))
    if n.endswith(".py")])
DOCS = ["APPS.md", "LICENSE", "README.md", "SECURITY.md"]
SKILL = ["skills/workspace-only/SKILL.md"]
EXPECTED = {
    "claude-app": [".claude-plugin/plugin.json", "LICENSE"] + SKILL,
    "chatgpt-app": ["workspace-only/LICENSE", "workspace-only/SKILL.md"],
    "claude-code": PROGRAM + DOCS + SKILL + [
        ".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "hooks/hooks.json"],
    "codex": PROGRAM + DOCS + SKILL + [
        ".codex-plugin/plugin.json", ".agents/plugins/marketplace.json"],
    "other-tools": PROGRAM + DOCS + SKILL + ["instructions/AGENTS.md"],
}
SOURCE_PARTS = ("../skill", "bin", "hooks", "instructions", "skills", "workspace_only",
                ".agents", ".claude-plugin", ".codex-plugin")
PLANTED = "planted marker 5521"


def zip_of(built, name):
    return next(path for path, _, _ in built if path.endswith("-%s.zip" % name))


def unpack(archive, target):
    """With `unzip`, as a person would: it keeps the permissions stored in the package."""
    os.makedirs(target, exist_ok=True)  # unzip makes only the last folder itself
    subprocess.run([UNZIP, "-q", archive, "-d", target], check=True)
    return target


def frontmatter(text):
    head = re.match(r"---\n(.*?)\n---\n", text, re.S).group(1)
    return dict(line.split(": ", 1) for line in head.splitlines())


class Packages(Sandbox):
    def build(self):
        return package.build(self.path("dist"))

    def test_each_package_holds_exactly_its_listed_files(self):
        built = self.build()
        self.assertEqual(len(built), len(EXPECTED))
        for name, files in EXPECTED.items():
            with zipfile.ZipFile(zip_of(built, name)) as archive:
                self.assertEqual(archive.namelist(), sorted(files), name)
                for entry in archive.infolist():
                    mode = entry.external_attr >> 16
                    self.assertTrue(stat.S_ISREG(mode), entry.filename)
                    self.assertEqual(stat.S_IMODE(mode),
                                     0o755 if entry.filename.startswith("bin/") else 0o644)

    def copy_of_source(self):
        source = self.path("source")
        for part in SOURCE_PARTS:
            shutil.copytree(os.path.join(ROOT, part), os.path.join(source, part),
                            ignore=shutil.ignore_patterns("__pycache__"))
        for name in DOCS:
            shutil.copy(os.path.join(ROOT, name), source)
        patcher = mock.patch.object(package, "ROOT", source)
        patcher.start()
        self.addCleanup(patcher.stop)
        return source

    def test_stray_files_stay_out(self):
        source = self.copy_of_source()
        for name in ("skills/workspace-only/.env", "workspace_only/notes.txt", "bin/extra",
                     "workspace_only/__pycache__/x.pyc", "../skill/workspace-only/id_rsa",
                     ".claude-plugin/settings.json", ".cx-probe/file", "hooks/other.json"):
            put(os.path.join(source, name), PLANTED)
        for path, _, _ in self.build():
            with zipfile.ZipFile(path) as archive:
                for entry in archive.namelist():
                    self.assertNotIn(PLANTED, archive.read(entry).decode(), path + " " + entry)

    def refused_for(self, spoil):
        source = self.copy_of_source()
        spoil(source)
        self.assertRefused(self.build)
        self.assertFalse(os.path.exists(self.path("dist")), "something was written")

    def replace(self, path, make):
        os.remove(path)
        make(self.outside, path)

    def test_a_linked_file_is_refused(self):
        self.refused_for(lambda s: self.replace(s + "/../skill/workspace-only/SKILL.md", os.symlink))

    def test_a_hard_linked_file_is_refused(self):
        self.refused_for(lambda s: self.replace(s + "/instructions/AGENTS.md", os.link))

    def test_a_linked_folder_is_refused(self):
        def spoil(source):
            shutil.move(source + "/skills", self.path("moved"))
            os.symlink(self.path("moved"), source + "/skills")
        self.refused_for(spoil)

    def test_a_missing_file_is_refused(self):
        self.refused_for(lambda s: os.remove(s + "/APPS.md"))

    def test_it_does_not_write_through_a_link(self):
        self.folder("dist")
        os.symlink(self.outside, self.path("dist", "workspace-only-claude-app.zip"))
        self.assertRefused(self.build)
        with open(self.outside) as handle:
            self.assertEqual(handle.read(), "harmless marker\n")

    def test_the_skill_packages_have_the_shape_the_apps_ask_for(self):
        built = self.build()
        with zipfile.ZipFile(zip_of(built, "claude-app")) as archive:
            manifest = json.loads(archive.read(".claude-plugin/plugin.json"))
            skill = archive.read("skills/workspace-only/SKILL.md")
            # chat and Cowork refuse a whole plugin that has bin/, and hooks would not protect
            self.assertFalse([n for n in archive.namelist() if n.startswith(("bin/", "hooks/"))])
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json")) as handle:
            self.assertNotEqual(manifest["name"], json.load(handle)["name"])
        with zipfile.ZipFile(zip_of(built, "chatgpt-app")) as archive:
            self.assertEqual(archive.read("workspace-only/SKILL.md"), skill)
        meta = frontmatter(skill.decode())
        self.assertEqual(meta["name"], "workspace-only")
        self.assertLessEqual(len(meta["description"]), 1024)
        self.assertNotIn("<", meta["description"])
        self.assertIn("not a barrier", skill.decode())

    @unittest.skipUnless(UNZIP and os.name == "posix", "needs unzip: NOT TESTED")
    def test_an_unpacked_program_package_runs_on_its_own(self):
        unpacked = unpack(zip_of(self.build(), "other-tools"), self.path("unpacked"))
        program = os.path.join(unpacked, "bin", "workspace-only")
        state = ["--state", self.ctx.base]
        done = subprocess.run([program] + state + ["mcp-config", "--folder", self.work],
                              capture_output=True, text=True, cwd=self.tmp, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        server = json.JSONDecoder().raw_decode(done.stdout[done.stdout.index("{"):])[0]
        server = server["mcpServers"]["workspace-only"]
        calls = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {
            "name": "read_file", "arguments": {"path": path}}}) + "\n"
            for i, path in enumerate((self.file("home", "work", "app", "in.txt"), self.outside)))
        done = subprocess.run([server["command"]] + server["args"], input=calls, text=True,
                              capture_output=True, timeout=60)
        inside, outside = [json.loads(line)["result"] for line in done.stdout.splitlines()]
        self.assertFalse(inside.get("isError"))
        self.assertIn("harmless marker", json.dumps(inside))
        self.assertTrue(outside.get("isError"))
        self.assertNotIn("harmless marker", json.dumps(outside))


class Status(Sandbox):
    def test_the_apps_are_never_called_protected(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"CODEX_HOME": self.home + "/.codex"}), \
                contextlib.redirect_stdout(out):
            cli.print_protection(self.ctx)
        lines = out.getvalue().splitlines()
        start = next(i for i, line in enumerate(lines) if line.lstrip().startswith("Claude app"))
        end = next(i for i, line in enumerate(lines) if line.lstrip().startswith("Other tools"))
        apps = "\n".join(lines[start:end])
        self.assertEqual(apps.count("GUIDANCE ONLY at most"), 2)
        self.assertEqual(apps.count("NOT PROTECTED without it"), 2)
        self.assertEqual(apps.count("cannot be detected"), 2)
        for claim in ("ENFORCED", "PARTIAL"):
            self.assertNotIn(claim, apps.upper())

    def test_the_package_command_builds_and_says_nothing_was_installed(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--state", self.ctx.base, "package", "--out", self.path("dist")])
        self.assertEqual(code, 0)
        self.assertEqual(len(os.listdir(self.path("dist"))), 5)
        self.assertIn("Nothing was installed or uploaded.", out.getvalue())


@unittest.skipUnless(CLAUDE and UNZIP, "claude or unzip is missing: NOT TESTED")
class ReadByClaudeCode(Computer):
    """The same engine reads plugin manifests and skills for the app; the app itself is not run."""

    def environment(self, **extra):
        kept = {k: os.environ[k] for k in ("PATH", "LANG", "TERM", "TMPDIR") if k in os.environ}
        return dict(kept, HOME=self.home, CLAUDE_CONFIG_DIR=self.home + "/.claude",
                    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1", **extra)

    def unpacked(self, name):
        built = package.build(os.path.join(self.tmp, "dist"))
        return unpack(zip_of(built, name), os.path.join(self.tmp, "unpacked", name))

    def test_both_plugin_packages_pass_claude_plugin_validate(self):
        for name in ("claude-app", "claude-code"):
            done = subprocess.run([CLAUDE, "plugin", "validate", self.unpacked(name)],
                                  env=self.environment(), stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, name + ": " + done.stdout + done.stderr)

    def test_the_app_skill_is_offered_to_the_model(self):
        api = FakeApi({})
        self.addCleanup(api.close)
        done = subprocess.run(
            [CLAUDE, "-p", "hello", "--plugin-dir", self.unpacked("claude-app"),
             "--strict-mcp-config"],
            cwd=self.ws, env=self.environment(ANTHROPIC_BASE_URL=api.url,
                                              ANTHROPIC_API_KEY=TEST_KEY),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180)
        self.assertEqual(done.returncode, 0, done.stderr[-500:])
        self.assertTrue([b for b in api.bodies if "workspace-only-app:workspace-only" in b
                         and "For the Claude and ChatGPT apps" in b])


@unittest.skipUnless(CODEX and UNZIP, "codex or unzip is missing: NOT TESTED")
class ReadByCodex(RealCodex):
    def test_the_uploadable_skill_is_offered_to_the_model(self):
        built = package.build(os.path.join(self.tmp, "dist"))
        codex_home = os.path.join(self.home, ".codex")
        unpack(zip_of(built, "chatgpt-app"), os.path.join(codex_home, "skills"))
        api = self.fake({})
        put(os.path.join(codex_home, "config.toml"),
            'model = "gpt-5.5"\nmodel_provider = "fake"\n' + self.provider(api))
        done = subprocess.run([CODEX, "exec", "--skip-git-repo-check", "hello"], cwd=self.ws,
                              env=dict(os.environ), stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=180)
        self.assertEqual(done.returncode, 0, done.stderr[-500:])
        # Codex lists a skill as a root (`r0` = .../skills) and a path under it
        root = re.search(r"`(r\d+)` = `%s`" % re.escape(codex_home + "/skills"), api.bodies[0])
        self.assertIn("(file: %s/workspace-only/SKILL.md)" % root.group(1), api.bodies[0])


if __name__ == "__main__":
    unittest.main()
