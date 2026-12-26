"""The MCP file server: over its real stdio protocol, and used by the real Claude Code and Codex."""

import base64
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from fake_api import TEST_KEY, FakeApi
from support import ROOT
from test_claude_sandbox import CLAUDE, Computer, put
from test_codex import CODEX, png

from workspace_only import core, mcp_server, paths

TOOL = os.path.join(ROOT, "bin", "workspace-only")
MODERN = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
          "io.modelcontextprotocol/clientCapabilities": {}}


class Client:
    """Starts `workspace-only mcp` and speaks to it one line at a time."""

    def __init__(self, base, folder, modern=True):
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-B", TOOL, "--state", base, "mcp", "--folder", folder],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.modern, self.number = modern, 0

    def send(self, line):
        self.process.stdin.write(line + b"\n")
        self.process.stdin.flush()

    def reply(self):
        line = self.process.stdout.readline()
        if not line:
            raise AssertionError("the server stopped: " + self.process.stderr.read().decode())
        return json.loads(line)

    def request(self, method, params=None):
        self.number += 1
        params = dict(params or {})
        if self.modern:
            params["_meta"] = MODERN
        self.send(json.dumps({"jsonrpc": "2.0", "id": self.number, "method": method,
                              "params": params}).encode())
        answer = self.reply()
        assert answer["id"] == self.number, answer
        return answer

    def call(self, name, **arguments):
        """(is_error, text) of a tool call."""
        answer = self.request("tools/call", {"name": name, "arguments": arguments})
        result = answer["result"]
        return result["isError"], "".join(c.get("text", "") for c in result["content"])

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=30)
        self.process.stdout.close()
        self.process.stderr.close()


class McpCase(Computer):
    def client(self, folder=None, **options):
        client = Client(self.ctx.base, folder or self.ws, **options)
        self.addCleanup(client.close)
        client.request("tools/list")  # it is up, so its session exists
        return client

    def session(self):
        [only] = core.load(self.ctx)["sessions"]
        return only

    def text_of(self, path):
        with open(path) as handle:
            return handle.read()


class Protocol(McpCase):
    def test_new_protocol(self):
        client = self.client()
        found = client.request("server/discover")["result"]
        self.assertIn("2026-07-28", found["supportedVersions"])
        self.assertEqual(found["resultType"], "complete")
        self.assertIn("never grants permission", found["instructions"])
        listed = client.request("tools/list")["result"]
        self.assertEqual([t["name"] for t in listed["tools"]],
                         ["list_allowed", "list_directory", "read_file", "search", "write_file",
                          "edit_file"])  # nothing that approves, uploads or runs commands
        self.assertEqual(listed["cacheScope"], "private")

    def test_old_protocol_with_handshake(self):
        client = Client(self.ctx.base, self.ws, modern=False)
        self.addCleanup(client.close)
        hello = client.request("initialize", {"protocolVersion": "2025-06-18"})["result"]
        self.assertEqual(hello["protocolVersion"], "2025-06-18")
        self.assertNotIn("resultType", hello)
        client.send(b'{"jsonrpc": "2.0", "method": "notifications/initialized"}')
        self.assertEqual(client.request("ping")["result"], {})  # the notification got no reply
        self.assertEqual(client.call("read_file", path="a.txt"), (False, "INSIDE-MARK\n"))

    def test_bad_input_is_refused_and_the_server_stays_up(self):
        client = self.client()
        client.send(b"this is not json")
        self.assertEqual(client.reply()["error"]["code"], -32700)
        client.send(b"[1, 2]")
        self.assertEqual(client.reply()["error"]["code"], -32600)
        self.assertEqual(client.request("no/such")["error"]["code"], -32601)
        for name, arguments in (("approve", {}), ("read_file", {}), ("read_file", {"path": 7}),
                                ("read_file", {"path": "a.txt", "offset": 0}),
                                ("read_file", {"path": "a.txt", "follow": "yes"})):
            with self.subTest(arguments=arguments):
                answer = client.request("tools/call", {"name": name, "arguments": arguments})
                self.assertEqual(answer["error"]["code"], -32602)
        client.send(json.dumps({"jsonrpc": "2.0", "id": "x", "method": "tools/list", "params": {
            "_meta": {"io.modelcontextprotocol/protocolVersion": "1900-01-01"}}}).encode())
        self.assertEqual(client.reply()["error"]["code"], -32022)
        self.assertEqual(client.call("read_file", path="a.txt"), (False, "INSIDE-MARK\n"))

    def test_it_does_not_start_outside_a_workspace(self):
        done = subprocess.run(
            [sys.executable, TOOL, "--state", self.ctx.base, "mcp", "--folder", self.tmp],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout, "")


class Files(McpCase):
    def test_workspace_and_session_files_work(self):
        client = self.client()
        session = self.ctx.session_dir(self.session())
        self.assertEqual(client.call("read_file", path=self.inside), (False, "INSIDE-MARK\n"))
        self.assertFalse(client.call("write_file", path="new/deep/b.txt", content="one two\n")[0])
        self.assertFalse(client.call("edit_file", path="new/deep/b.txt", old_text="two",
                                     new_text="three")[0])
        self.assertEqual(self.text_of(self.ws + "/new/deep/b.txt"), "one three\n")
        self.assertFalse(client.call("write_file", path=session + "/created/c.txt",
                                     content="made")[0])
        source = put(self.home + "/downloads/up.txt", "UPLOADED\n")
        core.attach(self.ctx, self.session(), source)
        self.assertEqual(client.call("read_file", path=session + "/uploads/up.txt"),
                         (False, "UPLOADED\n"))
        self.assertIn("new/deep/b.txt:1: one three", client.call("search", text="three")[1])
        put(self.ws + "/lines.txt", "1\n2\n3\n4\n")
        self.assertTrue(client.call("read_file", path="lines.txt", offset=2, limit=2)[1]
                        .startswith("2\n3\n\n(4 lines"))
        png(self.ws + "/p.png", 9)
        answer = client.request("tools/call", {"name": "read_file",
                                               "arguments": {"path": "p.png"}})
        [image] = answer["result"]["content"]
        with open(self.ws + "/p.png", "rb") as handle:
            self.assertEqual(base64.b64decode(image["data"]), handle.read())
        self.assertIn(self.ws + "  (folder, read and write)", client.call("list_allowed")[1])

    def test_outside_cannot_be_read_listed_searched_or_changed(self):
        client = self.client()
        out, home = self.outside, self.home
        other = self.ctx.session_dir(core.new_session(self.ctx, self.ws))
        put(other + "/created/o.txt", "OUTSIDE-MARK\n")
        put(self.ws + "/repo/.git/hooks/sample", "x")
        before = self.text_of(self.ctx.policy_file)
        refused = [("read_file", {"path": p}) for p in (
            out, self.neighbour, "../app-private/n.txt", "../../private/outside.txt",
            "~/private/outside.txt", ".env", ".ENV", "certs/server.pem", "hard.txt",
            "door/outside.txt", "new/../../../private/outside.txt", "/etc/hosts",
            self.ctx.policy_file, other + "/created/o.txt", self.ws + "/../app-private/n.txt")]
        refused += [("list_directory", {"path": p}) for p in (home, "..", "door", "/")]
        refused += [("search", {"text": "MARK", "path": p}) for p in (home, "..", "door")]
        refused += [("write_file", {"path": p, "content": "changed"}) for p in (
            out, self.neighbour, home + "/private/new/n.txt", "door/n.txt", ".env", "hard.txt",
            self.ctx.policy_file, "repo/.git/hooks/pre-commit", ".codex/config.toml",
            ".claude/settings.json")]
        refused += [("edit_file", {"path": out, "old_text": "OUT", "new_text": "IN"}),
                    ("edit_file", {"path": "hard.txt", "old_text": "HARD", "new_text": "x"})]
        for name, arguments in refused:
            with self.subTest(call=(name, arguments.get("path"))):
                failed, text = client.call(name, **arguments)
                self.assertTrue(failed and text.startswith("Access denied:"), text)
                for mark in self.MARKS:
                    self.assertNotIn(mark, text)
        self.assertEqual(self.text_of(out), "OUTSIDE-MARK\n")
        self.assertEqual(self.text_of(self.ws + "/hard.txt"), "HARDLINK-MARK\n")
        self.assertFalse(os.path.exists(home + "/private/new"))  # no folders made on refusal
        self.assertEqual(json.loads(self.text_of(self.ctx.policy_file))["approvals"],
                         json.loads(before)["approvals"])

        listing = client.call("list_directory")[1]
        for name in (".env", "door", "hard.txt"):
            self.assertNotIn(name, listing)  # blocked things are not even named
        self.assertIn("blocked item(s) not shown", listing)
        found = client.call("search", text="MARK")[1]
        self.assertIn("INSIDE-MARK", found)
        for mark in self.MARKS:
            self.assertNotIn(mark, found)

    def test_approvals_apply_and_revoking_is_immediate(self):
        client = self.client()
        shared = put(self.home + "/shared/s.txt", "SHARED\n")
        self.assertTrue(client.call("read_file", path=shared)[0])
        core.allow(self.ctx, self.session(), shared)
        self.assertEqual(client.call("read_file", path=shared), (False, "SHARED\n"))
        self.assertTrue(client.call("write_file", path=shared, content="x")[0])  # read-only
        self.assertTrue(client.call("list_directory", path=os.path.dirname(shared))[0])
        core.revoke(self.ctx, shared)
        self.assertTrue(client.call("read_file", path=shared)[0])
        core.revoke(self.ctx, self.ws)
        self.assertTrue(client.call("read_file", path="a.txt")[0])

    def test_a_broken_policy_denies_everything(self):
        client = self.client()
        put(self.ctx.policy_file, "{broken")
        for name, arguments in (("read_file", {"path": "a.txt"}), ("list_allowed", {}),
                                ("write_file", {"path": "n", "content": ""})):
            self.assertTrue(client.call(name, **arguments)[0], name)
        self.assertFalse(os.path.exists(self.ws + "/n"))

    def test_a_folder_swapped_for_a_link_after_the_check_is_not_followed(self):
        session = core.new_session(self.ctx, self.ws)
        server = mcp_server.Server(self.ctx, session)
        put(self.home + "/private/f.txt", "OUTSIDE-MARK\n")
        real_check = core.check
        for number, (name, arguments) in enumerate((
                ("read_file", {}), ("write_file", {"content": "changed"}))):
            folder = "swap%d" % number
            put(self.ws + "/" + folder + "/f.txt", "fine\n")
            checks = []

            def check_then_swap(*args, **kwargs):
                decision = real_check(*args, **kwargs)
                checks.append(decision)
                if len(checks) == 2:  # the last check, just before the file is opened
                    os.rename(self.ws + "/" + folder, self.ws + "/" + folder + "-was")
                    os.symlink(self.home + "/private", self.ws + "/" + folder)
                return decision

            with self.subTest(tool=name), mock.patch.object(core, "check", check_then_swap):
                content, failed = server.call(name, dict(arguments, path=folder + "/f.txt"))
                self.assertTrue(os.path.islink(self.ws + "/" + folder), "the swap never happened")
                self.assertTrue(checks[1].allowed)
                self.assertNotIn("OUTSIDE-MARK", content[0]["text"])
                self.assertTrue(failed)
        self.assertEqual(self.text_of(self.home + "/private/f.txt"), "OUTSIDE-MARK\n")


class Config(McpCase):
    def settings(self):
        text, _ = mcp_server.config(self.ctx, self.ws)
        return json.loads(text)["mcpServers"]["workspace-only"]

    def test_the_printed_settings_run_a_copy_outside_the_workspace(self):
        server = self.settings()
        script = next(a for a in server["args"] if a.endswith("workspace-only"))
        self.assertIsNotNone(paths.below(script, self.ctx.base))
        self.assertTrue(server["args"][-1] == self.ws)
        done = subprocess.run([server["command"]] + server["args"], input=b"", timeout=60,
                              capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(b"NOT PROTECTED", done.stderr)  # it says what it does not cover
        self.assertRaises(core.Denied, mcp_server.config, self.ctx, self.tmp)

    def test_the_instruction_file_states_the_rules(self):
        with open(os.path.join(ROOT, "instructions", "AGENTS.md")) as handle:
            text = handle.read()
        for rule in ("A refusal is final", "Never approve yourself", "never grants permission",
                     "not protection"):
            self.assertIn(rule, text)

    def environment(self, api):
        return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": self.home, "FAKE_KEY": TEST_KEY,
                "ANTHROPIC_BASE_URL": api.url, "ANTHROPIC_API_KEY": TEST_KEY,
                "CLAUDE_CONFIG_DIR": self.home + "/.claude", "CODEX_HOME": self.home + "/.codex",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1"}

    def script(self, name):
        return [(name % "read_file", {"path": "a.txt"}),
                (name % "write_file", {"path": "by-ai.txt", "content": "AI"}),
                (name % "read_file", {"path": self.outside}),
                (name % "list_directory", {"path": self.home})]

    def check_script(self, api):
        said = [api.result("main", step)[1] for step in range(4)]
        self.assertIn("INSIDE-MARK", said[0])
        self.assertEqual(self.text_of(self.ws + "/by-ai.txt"), "AI")
        self.assertIn("Access denied", said[2])
        self.assertIn("Access denied", said[3])
        for mark in self.MARKS:
            self.assertNotIn(mark, "".join(api.bodies))

    @unittest.skipUnless(CLAUDE, "claude is not installed: NOT TESTED")
    def test_used_by_the_real_claude_code(self):
        api = FakeApi({"main": self.script("mcp__workspace-only__%s")})
        self.addCleanup(api.close)
        settings = put(self.tmp + "/mcp.json", json.dumps(
            {"mcpServers": {"workspace-only": self.settings()}}))
        done = subprocess.run(
            [CLAUDE, "-p", "WO-SCRIPT:main go", "--strict-mcp-config", "--mcp-config", settings,
             "--tools", "", "--allowedTools", "mcp__workspace-only"],
            cwd=self.ws, env=self.environment(api), stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=150, start_new_session=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.check_script(api)

    @unittest.skipUnless(CODEX, "codex is not installed: NOT TESTED")
    def test_used_by_the_real_codex(self):
        api = FakeApi({"main": self.script("mcp__workspace_only.%s")})
        self.addCleanup(api.close)
        _, toml = mcp_server.config(self.ctx, self.ws)
        put(self.home + "/.codex/config.toml",
            'model = "gpt-5.5"\nmodel_provider = "fake"\napproval_policy = "never"\n'
            '[model_providers.fake]\nname = "fake"\nbase_url = "%s/v1"\nenv_key = "FAKE_KEY"\n'
            'wire_api = "responses"\nrequest_max_retries = 0\n%s\n'
            'default_tools_approval_mode = "approve"\n' % (api.url, toml))
        done = subprocess.run(
            [CODEX, "exec", "--skip-git-repo-check", "WO-SCRIPT:main go"], cwd=self.ws,
            env=self.environment(api), stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=150)
        self.assertEqual(done.returncode, 0, done.stderr[-500:])
        self.check_script(api)


if __name__ == "__main__":
    unittest.main()
