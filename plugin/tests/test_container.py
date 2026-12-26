"""The container option.

The first class checks what would be mounted; it needs no container program. The second runs a
real container and is skipped, not passed, without Docker or Podman and a local `alpine` image.
"""

import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from support import ROOT
from test_claude_sandbox import Computer, put

from workspace_only import container, core

TOOL = os.path.join(ROOT, "bin", "workspace-only")


def working_runtime():
    try:
        program = container.find_runtime()
    except core.Denied:
        return None
    has_image = subprocess.run([program, "image", "inspect", "alpine"], capture_output=True)
    return program if has_image.returncode == 0 else None


class Case(Computer):
    def build(self, **options):
        session = core.new_session(self.ctx, self.ws)
        argv = container.build_command(self.ctx, session, "docker", "img", ["tool", "-x"],
                                       **options)
        mounts = {}
        for position, argument in enumerate(argv):
            if argument == "--mount":
                fields = dict(f.partition("=")[::2] for f in argv[position + 1].split(","))
                mounts[fields["target"]] = fields
        return session, argv, mounts


@unittest.skipIf(os.name == "nt", "checked on macOS and Linux only")
class Command(Case):
    def test_only_allowed_folders_are_mounted_and_protected_files_covered(self):
        shared = put(self.home + "/shared/s.txt", "SHARED\n")
        put(self.ws + "/sub/.ssh/id", "KEY-MARK")
        put(self.ws + "/.git/hooks/pre-commit", "x")
        put(self.ws + "/.git/config", "[core]\n")
        session = core.new_session(self.ctx, self.ws)
        core.allow(self.ctx, session, shared, project=True)
        session, argv, mounts = self.build()
        sources = {m.get("source") for m in mounts.values()} - {None}
        for source in sources:  # never the home folder, a parent of it, or anything else outside
            self.assertTrue(source in (self.ws, shared, self.ctx.session_dir(session),
                                       self.ctx.base + "/empty")
                            or source.startswith(self.ws + "/.git/"), source)
        self.assertNotIn("readonly", mounts["/work"])
        self.assertNotIn("readonly", mounts["/session"])
        self.assertIn("readonly", mounts["/approved/1/s.txt"])
        for name in ("/work/.env", "/work/certs/server.pem", "/work/hard.txt"):
            self.assertEqual(mounts[name]["source"], self.ctx.base + "/empty", name)
            self.assertIn("readonly", mounts[name])
        self.assertEqual(mounts["/work/sub/.ssh"]["type"], "tmpfs")
        for name in ("/work/.git/hooks", "/work/.git/config"):
            self.assertIn("readonly", mounts[name])
        self.assertEqual(argv[argv.index("--network") + 1], "none")
        for flag in ("--cap-drop", "--read-only", "--user", "no-new-privileges"):
            self.assertIn(flag, argv)
        self.assertNotIn("--privileged", argv)
        self.assertEqual(argv[-3:], ["img", "tool", "-x"])

    def test_an_approved_protected_file_is_not_covered(self):
        first = core.new_session(self.ctx, self.ws)
        core.allow(self.ctx, first, self.ws + "/.env", project=True)
        _, _, mounts = self.build()
        self.assertNotIn("/work/.env", mounts)

    def test_bad_options_are_refused(self):
        session = core.new_session(self.ctx, self.ws)
        for image, variables in (("--privileged", ()), ("img", ("A=1",)), ("img", ("-v",))):
            self.assertRaises(core.Denied, container.build_command, self.ctx, session, "docker",
                              image, ["x"], False, variables)
        put(self.ws + "/a,b/.env", "x")
        self.assertRaises(core.Denied, container.build_command, self.ctx, session, "docker",
                          "img", ["x"])

    def run_tool(self, path, *arguments):
        return subprocess.run(
            [sys.executable, TOOL, "--state", self.ctx.base, "container", "--folder", self.ws,
             "--image", "img"] + list(arguments), env=dict(os.environ, PATH=path),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def test_without_a_container_program_nothing_starts(self):
        done = self.run_tool(self.tmp, "--", "tool")
        self.assertEqual(done.returncode, 1)
        self.assertIn("NOT PROTECTED", done.stderr)
        self.assertEqual(core.load(self.ctx)["sessions"], {})

    def test_the_command_reaches_the_container_program(self):
        record = self.tmp + "/record.json"
        fake = put(self.tmp + "/bin/docker", "#!%s\nimport json, sys\nif sys.argv[1] == 'run':\n"
                   "    json.dump(sys.argv[1:], open(%r, 'w'))\n" % (sys.executable, record))
        os.chmod(fake, 0o700)
        done = self.run_tool(os.path.dirname(fake), "--", "tool", "--network=host")
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(record) as handle:
            argv = json.load(handle)
        self.assertEqual(argv[-3:], ["img", "tool", "--network=host"])  # after the image: inert
        self.assertEqual(argv[argv.index("--network") + 1], "none")
        # the network cannot be opened without a person at a terminal
        done = self.run_tool(os.path.dirname(fake), "--allow-network", "--", "tool")
        self.assertEqual(done.returncode, 1)
        self.assertIn("only you", done.stderr)


@unittest.skipUnless(shutil.which("docker") or shutil.which("podman"),
                     "no Docker or Podman: the container option is NOT TESTED")
class Real(Case):
    def test_inside_a_real_container(self):
        program = working_runtime()
        if not program:
            self.skipTest("Docker or Podman is not running, or has no alpine image: NOT TESTED")
        script = ("cat /work/a.txt; cat /work/.env /work/hard.txt /work/certs/server.pem "
                  "/work/door/outside.txt '%s' 2>/dev/null; wget -T 3 -qO- https://example.com "
                  "&& echo NETWORK-OPEN; echo made > /work/made.txt; echo done" % self.outside)
        session = core.new_session(self.ctx, self.ws)
        argv = container.build_command(self.ctx, session, program, "alpine", ["sh", "-c", script])
        done = subprocess.run(argv, capture_output=True, text=True, timeout=180)
        self.assertIn("INSIDE-MARK", done.stdout, done.stderr)
        self.assertIn("done", done.stdout)
        for mark in self.MARKS + ("NETWORK-OPEN",):
            self.assertNotIn(mark, done.stdout)
        self.assertTrue(os.path.isfile(self.ws + "/made.txt"))


if __name__ == "__main__":
    unittest.main()
