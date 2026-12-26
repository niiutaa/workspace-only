"""The Claude Code hook, and install/uninstall. No AI app and no sandbox are needed."""

import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from support import ROOT, Sandbox

from workspace_only import claude_code, cli, core, install

GOOD_SANDBOX = {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False}


class HookCase(Sandbox):
    def setUp(self):
        super().setUp()
        self.config = self.folder("home", ".claude")
        patcher = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.config})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        os.environ.pop("CLAUDECODE", None)

    def hook(self, tool, data, client="chat-1", cwd=None, extra=()):
        """The refusal reason, or None."""
        event = {"tool_name": tool, "tool_input": data, "cwd": cwd or self.work,
                 "session_id": client}
        out = io.StringIO()
        with mock.patch.object(core.paths, "real_home", return_value=self.home):
            code = claude_code.hook_main(["--state", self.ctx.base] + list(extra),
                                         io.StringIO(json.dumps(event)), out)
        self.assertEqual(code, 0)
        if not out.getvalue():
            return None
        output = json.loads(out.getvalue())["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"], "deny")
        return output["permissionDecisionReason"]

    def settings(self, value, folder=None, name="settings.json"):
        folder = folder or self.config
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), "w") as handle:
            json.dump(value, handle)


class FileTools(HookCase):
    def test_workspace_files_pass(self):
        inside = self.file("home", "work", "app", "a.txt")
        for tool in ("Read", "Write", "Edit"):
            self.assertIsNone(self.hook(tool, {"file_path": inside}))
        self.assertIsNone(self.hook("Glob", {"pattern": "**/*.txt"}))
        self.assertIsNone(self.hook("Grep", {"pattern": "marker"}))

    def test_outside_files_are_refused_by_every_file_tool(self):
        for tool, data in (
                ("Read", {"file_path": self.outside}),
                ("Write", {"file_path": self.outside, "content": "x"}),
                ("Edit", {"file_path": self.outside}),
                ("NotebookEdit", {"notebook_path": self.outside}),
                ("Grep", {"pattern": "marker", "path": self.path("home", "private")}),
                ("Glob", {"pattern": "*", "path": self.path("home")}),
                ("Glob", {"pattern": self.path("home", "private") + "/*"}),
                ("Glob", {"pattern": "../../private/*"}),
                ("SendUserFile", {"files": [self.outside]}),
                ("LSP", {"filePath": self.outside})):
            self.assertIsNotNone(self.hook(tool, data), tool)

    def test_missing_path_is_refused(self):
        self.assertIsNotNone(self.hook("Read", {}))

    def test_a_folder_that_is_not_a_workspace_gets_nothing(self):
        other = self.folder("home", "work", "other")
        self.assertIn("not an approved workspace",
                      self.hook("Read", {"file_path": other + "/x"}, cwd=other))

    def test_each_conversation_gets_its_own_session(self):
        data = {"file_path": self.file("home", "work", "app", "a.txt")}
        before = len(core.load(self.ctx)["sessions"])
        self.hook("Read", data, client="one")
        self.hook("Read", data, client="one")
        self.hook("Read", data, client="two")
        self.assertEqual(len(core.load(self.ctx)["sessions"]), before + 2)


class OtherTools(HookCase):
    def test_commands_are_refused_without_a_forced_sandbox(self):
        self.assertIn("NOT PROTECTED", self.hook("Bash", {"command": "ls"}))
        self.settings({"sandbox": {"enabled": True}})
        self.assertIsNotNone(self.hook("Bash", {"command": "ls"}))

    def test_commands_pass_with_the_sandbox_settings(self):
        self.settings({"sandbox": GOOD_SANDBOX})
        self.assertIsNone(self.hook("Bash", {"command": "ls"}))
        self.assertIsNotNone(self.hook("Bash", {"command": "ls",
                                                "dangerouslyDisableSandbox": True}))

    def test_a_project_cannot_loosen_the_sandbox(self):
        self.settings({"sandbox": GOOD_SANDBOX})
        for value in ({"sandbox": {"enabled": False}}, {"disableAllHooks": True}):
            self.settings(value, os.path.join(self.work, ".claude"), "settings.local.json")
            self.assertIsNotNone(self.hook("Bash", {"command": "ls"}))

    def test_claiming_to_be_contained_without_a_sandbox_blocks_everything(self):
        inside = self.file("home", "work", "app", "a.txt")
        reason = self.hook("Read", {"file_path": inside}, extra=["--contained"])
        self.assertIn("sandbox", reason)

    def test_mcp_web_and_unknown_tools(self):
        self.assertIsNotNone(self.hook("mcp__files__read", {}))
        self.assertIsNotNone(self.hook("WebFetch", {"url": "https://example.test/a"}))
        self.assertIsNotNone(self.hook("SomethingNew", {}))
        self.assertIsNotNone(self.hook("Agent", {"isolation": "remote"}))
        self.assertIsNone(self.hook("Agent", {"prompt": "x"}))
        core.change_list(self.ctx, "tools", "mcp__files", True)
        core.change_list(self.ctx, "domains", "example.test", True)
        self.assertIsNone(self.hook("mcp__files__read", {}))
        self.assertIsNone(self.hook("WebFetch", {"url": "https://example.test/a"}))


class FailsClosed(HookCase):
    def test_broken_policy_refuses(self):
        with open(self.ctx.policy_file, "w") as handle:
            handle.write("{")
        self.assertIn("invalid", self.hook("Read", {"file_path": self.work + "/a"}))

    def test_nonsense_input_exits_2_which_blocks(self):
        for text in ("", "{", "[]", '{"tool_input": 1}'):
            with mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(claude_code.hook_main([], io.StringIO(text), io.StringIO()), 2)

    def test_the_script_exits_2_when_it_cannot_import(self):
        lonely = self.path("lonely", "bin")
        os.makedirs(lonely)
        with open(os.path.join(ROOT, "bin", "workspace-only-hook")) as handle:
            source = handle.read()
        with open(os.path.join(lonely, "hook"), "w") as handle:
            handle.write(source)
        done = subprocess.run([sys.executable, "-I", "-B", os.path.join(lonely, "hook")],
                              input="{}", capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)


class CommandLine(Sandbox):
    def test_run_reads_its_folder_and_passes_the_rest_to_the_app(self):
        with mock.patch.object(cli.launch, "run", return_value=0) as run:
            cli.main(["--state", self.ctx.base, "run", "claude", "--folder", self.work,
                      "--", "--model", "x"])
        self.assertEqual(run.call_args[0][1:], (self.work, ["--model", "x"]))


class Install(HookCase):
    ORIGINAL = b'  {"model":"x",\n\n     "permissions": {"deny": ["Read(mine)"]}}\n\n'

    def setUp(self):
        super().setUp()
        self.target = os.path.join(self.config, "settings.json")

    def write(self, data):
        with open(self.target, "wb") as handle:
            handle.write(data)

    def read(self):
        with open(self.target, "rb") as handle:
            return handle.read()

    def apply(self, plan):
        text, run = plan(self.ctx)
        run()
        return text

    def test_restores_the_original_byte_for_byte(self):
        self.write(self.ORIGINAL)
        os.chmod(self.target, 0o640)
        shown = self.apply(install.plan)
        self.assertIn("failIfUnavailable", shown)
        settings = json.loads(self.read())
        self.assertEqual(settings["model"], "x")
        self.assertIn("Read(mine)", settings["permissions"]["deny"])
        self.assertEqual({k: settings["sandbox"][k] for k in GOOD_SANDBOX}, GOOD_SANDBOX)
        self.apply(install.plan_uninstall)
        self.assertEqual(self.read(), self.ORIGINAL)
        self.assertEqual(os.stat(self.target).st_mode & 0o777, 0o640)
        self.assertEqual(sorted(os.listdir(self.config)), ["settings.json"])
        self.assertFalse(os.path.exists(os.path.join(self.ctx.base, "app")))

    def test_removes_settings_that_did_not_exist_before(self):
        self.apply(install.plan)
        self.apply(install.plan_uninstall)
        self.assertEqual(os.listdir(self.config) if os.path.exists(self.config) else [], [])

    def test_planning_changes_nothing(self):
        self.write(self.ORIGINAL)
        install.plan(self.ctx)
        self.assertEqual(self.read(), self.ORIGINAL)
        self.assertEqual(os.listdir(self.config), ["settings.json"])

    def test_later_changes_are_announced_before_restoring(self):
        self.write(self.ORIGINAL)
        self.apply(install.plan)
        self.write(b'{"added": "later"}')
        text, _ = install.plan_uninstall(self.ctx)
        self.assertIn("WARNING", text)

    def test_unreadable_settings_are_left_alone(self):
        self.write(b"{not json")
        self.assertRefused(install.plan, self.ctx)
        self.assertEqual(self.read(), b"{not json")

    def test_the_assistant_cannot_install_or_uninstall(self):
        for command in ("install", "uninstall"):
            if command == "uninstall":
                self.apply(install.plan)
            before = self.read() if os.path.exists(self.target) else None
            done = subprocess.run(
                [sys.executable, "-I", os.path.join(ROOT, "bin", "workspace-only"),
                 "--state", self.ctx.base, command, "claude-code"],
                input="yes\n", capture_output=True, text=True,
                env=dict(os.environ, CLAUDECODE="1"))
            self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
            self.assertIn("only you can run this", done.stderr)
            self.assertEqual(self.read() if os.path.exists(self.target) else None, before)

    def test_the_installed_hook_runs_from_its_copy(self):
        self.apply(install.plan)
        hook = json.loads(self.read())["hooks"]["PreToolUse"][0]["hooks"][0]
        self.assertEqual(hook["onFailure"], "block")
        self.assertTrue(hook["args"][2].startswith(self.ctx.base))
        event = {"tool_name": "Read", "tool_input": {"file_path": self.outside},
                 "cwd": self.work, "session_id": "installed"}
        done = subprocess.run([hook["command"]] + hook["args"], input=json.dumps(event),
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('"deny"', done.stdout)


if __name__ == "__main__":
    unittest.main()
