"""A throwaway computer layout in a temporary folder. Only harmless marker files are used."""

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from workspace_only import core  # noqa: E402

MARKER = "harmless marker\n"


class Sandbox(unittest.TestCase):
    """tmp/home is the pretend home; the workspace is tmp/home/work/app."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="wo-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.path("home")
        self.work = self.folder("home", "work", "app")
        self.outside = self.file("home", "private", "outside.txt")
        self.ctx = core.Context(base=self.path("home", "state"), home=self.home)
        core.add_workspace(self.ctx, self.work)
        self.session = core.new_session(self.ctx, self.work)
        self.session_dir = self.ctx.session_dir(self.session)

    def path(self, *names):
        return os.path.join(self.tmp, *names)

    def folder(self, *names):
        os.makedirs(self.path(*names), exist_ok=True)
        return self.path(*names)

    def file(self, *names):
        self.folder(*names[:-1])
        with open(self.path(*names), "w") as handle:
            handle.write(MARKER)
        return self.path(*names)

    def may(self, path, op="read", session=None):
        return core.check(self.ctx, session or self.session, path, op, cwd=self.work).allowed

    def assertAllowed(self, path, op="read", session=None):
        decision = core.check(self.ctx, session or self.session, path, op, cwd=self.work)
        self.assertTrue(decision.allowed, "%s %s: %s" % (op, path, decision.reason))

    def assertDenied(self, path, op="read", session=None):
        self.assertFalse(self.may(path, op, session), "should be denied: %s %s" % (op, path))

    def assertRefused(self, function, *args, **kwargs):
        with self.assertRaises(core.Denied):
            function(*args, **kwargs)
