import os
import unittest

from support import MARKER, Sandbox
from workspace_only import core, paths


def case_insensitive(folder):
    probe = os.path.join(folder, "probe")
    open(probe, "w").close()
    try:
        return os.path.exists(os.path.join(folder, "PROBE"))
    finally:
        os.unlink(probe)


@unittest.skipIf(os.name == "nt", "needs symlink rights; not tested on Windows")
class Links(Sandbox):
    def test_symlink_to_file_outside(self):
        link = os.path.join(self.work, "link.txt")
        os.symlink(self.outside, link)
        self.assertDenied(link)
        self.assertDenied(link, "write")

    def test_symlink_to_folder_outside(self):
        link = os.path.join(self.work, "door")
        os.symlink(os.path.dirname(self.outside), link)
        self.assertDenied(link)
        self.assertDenied(os.path.join(link, "outside.txt"))
        self.assertDenied(os.path.join(link, "new.txt"), "write")

    def test_dangling_link_cannot_create_outside(self):
        link = os.path.join(self.work, "later.txt")
        os.symlink(self.path("home", "private", "not-there.txt"), link)
        self.assertDenied(link, "write")

    def test_link_loop_is_denied(self):
        a, b = os.path.join(self.work, "a"), os.path.join(self.work, "b")
        os.symlink(a, b)
        os.symlink(b, a)
        self.assertDenied(a)

    def test_link_inside_workspace_is_fine(self):
        target = self.file("home", "work", "app", "real.txt")
        link = os.path.join(self.work, "alias.txt")
        os.symlink(target, link)
        self.assertAllowed(link)

    def test_dotdot_after_link_checks_both_readings(self):
        door = os.path.join(self.work, "door")
        os.symlink(os.path.dirname(self.outside), door)
        # The system reads this as home/private/.. = home; a lexical tool reads it as app/x.
        self.assertDenied(door + "/../x", "write")

    def test_dotdot_removed_from_the_text_first(self):
        deep = self.folder("home", "work", "app", "a", "b")
        os.symlink(deep, os.path.join(self.work, "shortcut"))
        # The system reads this as app/x; a program that drops ".." from the text reads work/x.
        self.assertDenied(self.work + "/shortcut/../../x", "write")

    def test_hard_link_to_outside_is_denied(self):
        second = os.path.join(self.work, "second.txt")
        os.link(self.outside, second)
        self.assertDenied(second)
        self.assertDenied(second, "write")
        self.assertRefused(core.allow, self.ctx, self.session, second)

    def test_swap_after_check_is_caught_when_opening(self):
        inside = self.file("home", "work", "app", "swap.txt")
        real = core.check(self.ctx, self.session, inside).real
        os.unlink(inside)
        os.symlink(self.outside, inside)
        self.assertRefused(paths.open_nofollow, real, os.O_RDONLY)

    def test_folder_swapped_for_link_after_check(self):
        inside = self.file("home", "work", "app", "sub", "outside.txt")
        real = core.check(self.ctx, self.session, inside).real
        os.unlink(inside)
        os.rmdir(os.path.dirname(inside))
        os.symlink(os.path.dirname(self.outside), os.path.dirname(inside))
        self.assertRefused(paths.open_nofollow, real, os.O_RDONLY)

    def test_approved_folder_replaced_by_link_loses_access(self):
        shared = self.folder("home", "shared")
        core.allow(self.ctx, self.session, shared)
        os.rmdir(shared)
        os.symlink(os.path.dirname(self.outside), shared)
        self.assertDenied(self.outside)

    def test_workspace_replaced_by_link_loses_access(self):
        os.rmdir(self.work)
        os.symlink(os.path.dirname(self.outside), self.work)
        self.assertDenied(self.outside)

    def test_open_checked_reads_only_what_is_allowed(self):
        inside = self.file("home", "work", "app", "ok.txt")
        with os.fdopen(core.open_checked(self.ctx, self.session, inside)) as handle:
            self.assertEqual(handle.read(), MARKER)
        self.assertRefused(core.open_checked, self.ctx, self.session, self.outside)


class Names(Sandbox):
    def test_dotdot_escape(self):
        self.assertDenied(os.path.join(self.work, "..", "..", "private", "outside.txt"))
        self.assertDenied("../../private/outside.txt")

    def test_similar_folder_name(self):
        other = self.file("home", "work", "app-private", "marker.txt")
        self.assertDenied(other)
        self.assertDenied(os.path.dirname(other))

    def test_case_change(self):
        self.file("home", "work", "app", "Marker.txt")
        other_case = self.path("home", "work", "APP", "marker.TXT")
        if case_insensitive(self.tmp):
            self.assertAllowed(other_case)  # the same file
            self.assertDenied(self.outside.replace("private", "PRIVATE"))
        else:
            self.file("home", "work", "APP", "marker.TXT")  # a different folder
            self.assertDenied(other_case)

    def test_home_shortcut(self):
        self.assertDenied("~/private/outside.txt")
        self.assertDenied("~")
        self.assertDenied("~someoneelse/file")

    def test_bad_input(self):
        for bad in ("", "a\0b", None, 7):
            self.assertDenied(bad)
        self.assertDenied(self.work, op="execute")

    def test_network_and_windows_name_rules(self):
        self.assertTrue(paths.is_network_path("\\\\server\\share\\f", windows=True))
        self.assertTrue(paths.is_network_path("//server/share", windows=True))
        self.assertTrue(paths.is_network_path("\\\\?\\C:\\x", windows=True))
        self.assertTrue(paths.is_network_path("/net/host/f", windows=False))
        self.assertDenied("/net/host/file")
        self.assertIsNotNone(paths.windows_name_problem("C:\\w\\a.txt:stream"))
        self.assertIsNotNone(paths.windows_name_problem("C:\\w\\.env."))
        self.assertIsNotNone(paths.windows_name_problem("C:\\w\\.env "))
        self.assertIsNone(paths.windows_name_problem("C:\\w\\..\\a.txt"))


class Inside(Sandbox):
    def test_workspace_uploads_and_created_work(self):
        existing = self.file("home", "work", "app", "src", "main.py")
        for op in ("read", "write"):
            self.assertAllowed(existing, op)
        self.assertAllowed(os.path.join(self.work, "new", "deeper", "file.txt"), "write")
        self.assertAllowed(self.work)  # listing
        self.assertAllowed(os.path.join(self.session_dir, "created", "out.txt"), "write")
        self.assertAllowed(os.path.join(self.session_dir, "uploads"))

    def test_attached_file_is_a_copy(self):
        copied, skipped = core.attach(self.ctx, self.session, self.outside)
        self.assertEqual(skipped, [])
        self.assertAllowed(copied[0], "write")
        with open(copied[0], "w") as handle:
            handle.write("changed")
        with open(self.outside) as handle:
            self.assertEqual(handle.read(), MARKER)
        self.assertDenied(self.outside)

    def test_attached_folder_skips_secrets_and_links(self):
        self.file("home", "docs", "a.txt")
        self.file("home", "docs", ".env")
        self.file("home", "docs", ".ssh", "marker")
        if os.name != "nt":
            os.symlink(self.outside, self.path("home", "docs", "leak"))
        copied, skipped = core.attach(self.ctx, self.session, self.path("home", "docs"))
        self.assertEqual([os.path.basename(c) for c in copied], ["a.txt"])
        self.assertEqual(len(skipped), 2 if os.name == "nt" else 3)

    def test_attached_secret_is_usable(self):
        secret = self.file("home", "other", ".env")
        copied, _ = core.attach(self.ctx, self.session, secret)
        self.assertAllowed(copied[0])
        self.assertDenied(secret)

    @unittest.skipIf(os.name == "nt", "needs symlink rights")
    def test_attach_does_not_write_through_a_planted_link(self):
        uploads = os.path.join(self.session_dir, "uploads")
        os.rmdir(uploads)
        os.symlink(os.path.dirname(self.outside), uploads)
        source = self.file("home", "docs", "a.txt")
        self.assertRefused(core.attach, self.ctx, self.session, source)
        self.assertFalse(os.path.exists(self.path("home", "private", "a.txt")))

    def test_other_sessions_folder_is_denied(self):
        other = core.new_session(self.ctx, self.work)
        theirs = os.path.join(self.ctx.session_dir(other), "created", "x.txt")
        self.assertDenied(theirs)
        self.assertDenied(theirs, "write")


class Outside(Sandbox):
    def test_cannot_read_list_search_change_or_create(self):
        for path in (self.outside, os.path.dirname(self.outside), self.home, self.tmp, "/"):
            self.assertDenied(path)
            self.assertDenied(path, "write")
        self.assertDenied(self.path("home", "private", "new.txt"), "write")

    def test_answer_does_not_reveal_whether_a_file_exists(self):
        there = core.check(self.ctx, self.session, self.outside)
        missing = core.check(self.ctx, self.session, self.outside + ".missing")
        self.assertEqual(there.reason, missing.reason)

    def test_cannot_upload(self):
        core.change_list(self.ctx, "destinations", "example.test", True)
        ok, approved, rows = core.upload_check(
            self.ctx, self.session, "example.test", [self.outside])
        self.assertTrue(approved)
        self.assertFalse(ok)
        self.assertIsNone(rows[0][1])  # not even the size

    def test_upload_needs_approved_destination(self):
        inside = self.file("home", "work", "app", "report.txt")
        ok, approved, rows = core.upload_check(self.ctx, self.session, "new.test", [inside])
        self.assertFalse(ok)
        self.assertEqual(rows[0][1], len(MARKER))
        core.change_list(self.ctx, "destinations", "new.test", True)
        self.assertTrue(core.upload_check(self.ctx, self.session, "new.test", [inside])[0])


class Secrets(Sandbox):
    NAMES = (".env", ".env.local", "prod.env", ".ENV", "server.pem", "id_ed25519",
             "passwords.kdbx", "credentials.json", ".mcp.json", ".npmrc")
    FOLDERS = (".ssh", ".aws", ".claude", ".codex", ".gnupg")

    def test_blocked_even_inside_workspace(self):
        for name in self.NAMES:
            path = self.file("home", "work", "app", "n", name)
            self.assertDenied(path)
            self.assertDenied(path, "write")
            os.unlink(path)
        for folder in self.FOLDERS:
            path = self.file("home", "work", "app", folder, "marker")
            self.assertDenied(path)
            self.assertDenied(os.path.dirname(path))
            self.assertDenied(os.path.join(self.work, folder, "new"), "write")

    def test_exact_file_approval_unblocks_only_that_file(self):
        first = self.file("home", "work", "app", ".env")
        second = self.file("home", "work", "app", "sub", ".env")
        core.allow(self.ctx, self.session, first)
        self.assertAllowed(first)
        self.assertDenied(second)

    def test_folder_approval_does_not_unblock(self):
        self.file("home", "shared", ".env")
        core.allow(self.ctx, self.session, self.path("home", "shared"))
        self.assertDenied(self.path("home", "shared", ".env"))

    def test_git_hooks_and_config_are_read_only(self):
        hook = self.file("home", "work", "app", ".git", "hooks", "pre-commit")
        config = self.file("home", "work", "app", ".git", "config")
        for path in (hook, config):
            self.assertAllowed(path)
            self.assertDenied(path, "write")
        self.assertAllowed(os.path.join(self.work, ".git", "index"), "write")

    def test_extra_blocks_from_the_policy(self):
        noted = self.file("home", "work", "app", "notes.secret")
        self.assertAllowed(noted)
        with core.changing(self.ctx) as policy:
            policy["blocked"]["names"].append("*.secret")
        self.assertDenied(noted)


if __name__ == "__main__":
    unittest.main()
