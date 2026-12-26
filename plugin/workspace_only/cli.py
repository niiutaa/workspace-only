"""The workspace-only command."""

import argparse
import os
import shutil
import sys
import unittest

from . import (__version__, codex, container, core, install, install_codex, launch, mcp_server,
               package)
from .paths import Denied

APPS = ("Claude Code", "Codex", "Claude app", "ChatGPT app", "Other tools (MCP)")
# This computer cannot tell what is set in those accounts, so the status never depends on it.
APP_STATUS = {
    "Claude app": (
        "GUIDANCE ONLY at most, with the skill uploaded; NOT PROTECTED without it.",
        "Whether it is uploaded cannot be detected. Safest settings: APPS.md",
        "(the app's own limits were not tested; its Code tab is Claude Code, above)"),
    "ChatGPT app": (
        "GUIDANCE ONLY at most, with the skill uploaded; NOT PROTECTED without it.",
        "Whether it is uploaded cannot be detected. Safest settings: APPS.md",
        "(local tasks in the desktop app may follow `install codex`: not tested)"),
}


def show(text):
    """Make control characters visible, so a file name cannot rewrite what you are approving."""
    return "".join(c if c.isprintable() else "\\x%02x" % ord(c) for c in str(text))


def require_person(question):
    """Commands that grant or remove access need a person at a terminal.

    This stops an assistant that simply runs the command. It is not a security boundary: a program
    can fake a terminal. The boundary is that the assistant's sandbox cannot write the policy.
    """
    if os.environ.get("CLAUDECODE"):
        raise Denied("only you can run this: open your own terminal, outside Claude Code")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise Denied("only you can run this: it needs an interactive terminal")
    print(question)
    if input("Type yes to continue: ").strip() != "yes":
        raise Denied("not confirmed; nothing changed")


def session_of(ctx, args):
    return core.current_session(ctx, core.load(ctx), args.session)


def cmd_init(ctx, args):
    folder = os.path.abspath(args.folder)
    require_person("Let AI sessions read and change files in this workspace:\n  " +
                   show(os.path.realpath(folder)))
    print("Workspace added: " + show(core.add_workspace(ctx, folder)))


def cmd_session(ctx, args):
    if args.action == "new":
        session_id = core.new_session(ctx, args.target)
        print(session_id)
        print("Session folder: " + ctx.session_dir(session_id), file=sys.stderr)
    elif args.action == "list":
        for session_id, session in sorted(core.load(ctx)["sessions"].items()):
            print("%s  %s" % (session_id, show(session["workspace"])))
    else:
        if not args.target:
            raise Denied("say which session: workspace-only session delete <id>")
        if args.target not in core.load(ctx)["sessions"]:
            raise Denied("unknown session")
        items = core.session_contents(ctx, args.target)
        listing = "\n".join("  %8d  %s" % (size, show(name)) for name, size in items)
        require_person("Delete the session folder %s and everything in it?\n%s" %
                       (ctx.session_dir(args.target), listing or "  (it has no files)"))
        core.delete_session(ctx, args.target)
        print("Deleted.")


def listed(args):
    """(policy list, value) when the command is about a destination, domain or tool."""
    for key, value in (("destinations", args.destination), ("domains", args.domain),
                       ("tools", args.tool)):
        if value:
            return key, value
    return None


def cmd_allow(ctx, args):
    if listed(args):
        key, value = listed(args)
        require_person("Allow this %s: %s" % (key[:-1], show(value)))
        core.change_list(ctx, key, value, True)
        print("Allowed.")
        return
    if not args.path:
        raise Denied("give a path, --destination, --domain or --tool")
    session_id = session_of(ctx, args)
    full = os.path.abspath(os.path.expanduser(args.path))
    access = "read and change" if args.write else "read"
    until = "every session in this project" if args.project else "session " + session_id
    require_person("Let the AI %s this, for %s:\n  %s" %
                   (access, until, show(os.path.realpath(full))))
    real = core.allow(ctx, session_id, full, args.write, args.project)
    print("Allowed: " + show(real))
    print("In a normal Claude Code session, also run there:  /add-dir " + show(real))
    print("A protected session (`run claude`, `run codex`) picks it up after you restart it.")
    if install_codex.installed(ctx):
        print("Installed Codex settings include project approvals only after uninstall and "
              "install. Codex keeps protected files blocked even when approved.")


def restart_warning(ctx):
    for session_id in launch.stale_sessions(ctx, core.load(ctx)):
        print("RESTART NEEDED: protected session %s is running with the old access. Its commands "
              "keep it until you close that session." % session_id)


def cmd_revoke(ctx, args):
    if listed(args):
        key, value = listed(args)
        require_person("Remove this %s: %s" % (key[:-1], show(value)))
        print("Removed." if core.change_list(ctx, key, value, False) else "It was not allowed.")
        print("A running protected session keeps its old network rules until you close it.")
        return
    if not args.path:
        raise Denied("give a path, --destination, --domain or --tool")
    require_person("Remove access to:\n  " + show(args.path))
    removed = core.revoke(ctx, args.path)
    if removed:
        print("Removed %d approval(s). Checks and Claude Code file tools use this at once." % removed)
        if install_codex.refresh(ctx):
            print("Updated the installed Codex settings. Restart Codex for them to apply.")
        restart_warning(ctx)
    else:
        print("Nothing was approved under exactly that path.")
    try:
        session_id = session_of(ctx, args)
    except Denied:
        return
    decision = core.check(ctx, session_id, args.path, cwd=os.getcwd(), record=False)
    if decision.allowed:
        print("Note: it is still readable, through: " + decision.reason)


def cmd_attach(ctx, args):
    session_id = session_of(ctx, args)
    full = os.path.abspath(os.path.expanduser(args.path))
    require_person("Copy this into session %s for the AI to use:\n  %s" %
                   (session_id, show(os.path.realpath(full))))
    copied, skipped = core.attach(ctx, session_id, full)
    for name in copied:
        print("copied  " + show(name))
    for name in skipped:
        print("skipped " + show(name) + "  (protected, a link, or not an ordinary file)")


def cmd_check(ctx, args):
    session_id = session_of(ctx, args)
    op = "write" if args.write else "read"
    decision = core.check(ctx, session_id, args.path, op, cwd=os.getcwd())
    word = "ALLOWED" if decision.allowed else "DENIED"
    print("%s to %s: %s" % (word, op, show(args.path)))
    if decision.real and decision.real != args.path:
        print("Real location: " + show(decision.real))
    print("Why: " + show(decision.reason))
    print("This is what the policy says. An app obeys it only once its adapter is installed.")
    return 0 if decision.allowed else 1


def cmd_upload_check(ctx, args):
    ok, approved, rows = core.upload_check(
        ctx, session_of(ctx, args), args.destination, args.files, cwd=os.getcwd())
    print("Destination: %s (%s)" % (show(args.destination),
                                    "approved" if approved else "NOT approved"))
    for path, size, allowed, reason in rows:
        print("  %-7s %10s  %s  (%s)" % ("ok" if allowed else "BLOCKED",
                                         "-" if size is None else size, show(path), show(reason)))
    print("MAY UPLOAD" if ok else "MAY NOT UPLOAD")
    return 0 if ok else 1


def cmd_status(ctx, args):
    print("workspace-only %s" % __version__)
    print("Policy: " + ctx.policy_file)
    try:
        policy = core.load(ctx)
    except Denied as error:
        print("Nothing is allowed: %s" % show(error))
        print_protection(ctx)
        return 1
    print("Policy is valid.\n")
    try:
        session_id = core.current_session(ctx, policy, args.session)
    except Denied as error:
        session_id = None
        print("Session: none (%s)" % error)
    if session_id:
        workspace = policy["sessions"][session_id]["workspace"]
        print("Session:        " + session_id)
        state = "" if workspace in policy["workspaces"] else "  (REVOKED)"
        print("Workspace:      %s  [read and change]%s" % (show(workspace), state))
        print("Session folder: %s  [read and change]" % ctx.session_dir(session_id))
        mine = [a for a in policy["approvals"]
                if a["owner"] == (session_id if a["scope"] == "session" else workspace)]
        for item in mine:
            print("Approved %-6s %s  [%s, this %s]" %
                  (item["kind"], show(item["path"]),
                   "read and change" if item["access"] == "write" else "read only", item["scope"]))
    print("Upload destinations: " + (", ".join(map(show, policy["destinations"])) or "none"))
    print("Network domains:     " + (", ".join(map(show, policy["domains"])) or "none"))
    print("Extra tools:         " + (", ".join(map(show, policy["tools"])) or "none"))
    print("Always blocked: private keys, .env files, password stores, browser profiles, "
          "cloud credentials, AI app settings")
    restart_warning(ctx)
    print_protection(ctx)


def print_protection(ctx):
    print("\nProtection by app:")
    if os.environ.get("WORKSPACE_ONLY_SESSION"):
        print("  This is a protected session.")
    for app in APPS:
        if app == "Other tools (MCP)":
            print("  %-18s cannot be detected. The MCP server (`mcp-config`) limits only its own "
                  "tools:\n  %-18s a tool with its own file or shell access is NOT PROTECTED. "
                  "`container`: %s" % (app, "", "Docker or Podman found"
                                       if shutil.which("docker") or shutil.which("podman")
                                       else "needs Docker or Podman, not found"))
            continue
        if app == "Codex":
            print("  %-18s %s" % (app, install_codex.state(ctx)))
            print("  %-18s `workspace-only run codex`: profile, with MCP, browser and computer "
                  "control off (macOS tested)" % "")
            continue
        if app != "Claude Code":
            for number, line in enumerate(APP_STATUS[app]):
                print("  %-18s %s" % ("" if number else app, line))
            continue
        level = "PARTIAL (hook and command sandbox; MCP and other programs are not contained)" \
            if install.installed(ctx) else "NOT PROTECTED (not installed)"
        print("  %-18s %s" % (app, level))
        print("  %-18s only inside `workspace-only run claude`: whole app sandboxed "
              "(macOS tested)" % "")


def cmd_run(ctx, args):
    return (launch if args.app == "claude" else codex).run(ctx, args.folder, args.arguments)


def cmd_mcp(ctx, args):
    return mcp_server.serve(ctx, args.folder)


def cmd_mcp_config(ctx, args):
    as_json, as_toml = mcp_server.config(ctx, args.folder or os.getcwd())
    print("Add this to your tool's MCP settings yourself. JSON form (most tools):\n")
    print(as_json)
    print("\nTOML form (Codex):\n")
    print(as_toml)
    print("\nThe server reaches only what `workspace-only status` lists. It protects NOTHING if the "
          "tool also\nhas its own file or shell access: switch those off in the tool. "
          "Instructions for the AI:\n  " +
          os.path.join(launch.CODE, "instructions", "AGENTS.md"))


def cmd_container(ctx, args):
    if not args.arguments:
        raise Denied("say what to run: workspace-only container --image NAME -- command")
    if args.allow_network:
        require_person("Give the container the whole network? It can then send any file it can "
                       "read anywhere,\nand reach programs on this computer.")
    return container.run(ctx, args.image, args.arguments, args.folder, args.allow_network,
                         args.env)


def cmd_install(ctx, args):
    module = install if args.app == "claude-code" else install_codex
    text, apply = (module.plan if args.command == "install" else module.plan_uninstall)(ctx)
    if args.dry_run:
        print(text)
        print("\nNothing was changed (--dry-run).")
        return
    require_person(text)
    apply()
    print("Done. Restart the app's sessions for this to take effect.")


def cmd_package(ctx, args):
    for path, count, use in package.build(os.path.abspath(args.out)):
        print("%s  (%d files)\n    %s" % (show(path), count, use))
    print("\nNothing was installed or uploaded.")


def cmd_log(ctx, args):
    for r in core.read_log(ctx, args.lines):
        print("%s  %-11s %-10s %s  %s" % (r.get("time"), r.get("event"), r.get("decision"),
                                          show(r.get("path")), show(r.get("reason", ""))))


def cmd_test(ctx, args):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tests = os.path.join(root, "tests")
    if not os.path.isdir(tests):
        raise Denied("the tests come with the source folder, not with the packages")
    suite = unittest.defaultTestLoader.discover(tests, top_level_dir=tests)
    return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


def parser():
    top = argparse.ArgumentParser(prog="workspace-only", description="Limit AI assistants to "
                                  "the files you have given them.")
    top.add_argument("--state", help="folder for policy and sessions (for testing)")
    commands = top.add_subparsers(dest="command", required=True)

    def command(name, function, help_text, session=False):
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(function=function)
        if session:
            sub.add_argument("--session", help="session id (default: newest for this workspace)")
        return sub

    command("init", cmd_init, "register a workspace folder (you only)").add_argument("folder")

    sub = command("session", cmd_session, "create, list or delete session folders")
    sub.add_argument("action", choices=("new", "list", "delete"))
    sub.add_argument("target", nargs="?", help="folder for new, session id for delete")

    sub = command("allow", cmd_allow, "approve a path (you only)", session=True)
    sub.add_argument("path", nargs="?")
    sub.add_argument("--write", action="store_true", help="allow changes too")
    sub.add_argument("--project", action="store_true", help="keep for later sessions")
    sub.add_argument("--destination", help="approve an upload destination")
    sub.add_argument("--domain", help="approve a network domain")
    sub.add_argument("--tool", help="approve a tool or MCP server, e.g. mcp__name")

    sub = command("revoke", cmd_revoke, "remove an approval (you only)", session=True)
    sub.add_argument("path", nargs="?")
    sub.add_argument("--destination")
    sub.add_argument("--domain")
    sub.add_argument("--tool")

    command("attach", cmd_attach, "copy a file into the session (you only)",
            session=True).add_argument("path")

    sub = command("check", cmd_check, "is a path accessible, and why", session=True)
    sub.add_argument("path")
    sub.add_argument("--write", action="store_true", help="ask about changing it")

    sub = command("upload-check", cmd_upload_check, "may these files be sent there", session=True)
    sub.add_argument("destination")
    sub.add_argument("files", nargs="+")

    command("status", cmd_status, "what is accessible, and protection by app", session=True)
    command("log", cmd_log, "recent denials, approvals and uploads").add_argument(
        "-n", "--lines", type=int, default=30)
    sub = command("run", cmd_run, "start an app inside the sandbox (options for it go after --)")
    sub.add_argument("app", choices=("claude", "codex"))
    sub.add_argument("--folder", help="workspace to work in (default: this folder)")

    command("mcp", cmd_mcp, "serve allowed files to an AI tool over MCP (stdio)").add_argument(
        "--folder", help="workspace to serve (default: this folder)")
    command("mcp-config", cmd_mcp_config, "print the MCP settings for another tool").add_argument(
        "--folder", help="workspace to serve (default: this folder)")
    sub = command("container", cmd_container, "run a tool in a container (command goes after --)")
    sub.add_argument("--image", required=True, help="container image that holds the tool")
    sub.add_argument("--folder", help="workspace to work in (default: this folder)")
    sub.add_argument("--env", action="append", default=[], metavar="NAME",
                     help="pass this one environment variable in")
    sub.add_argument("--allow-network", action="store_true", help="open the network (you only)")

    for name in ("install", "uninstall"):
        sub = command(name, cmd_install, name + " support for an app (you only)")
        sub.add_argument("app", choices=("claude-code", "codex"))
        sub.add_argument("--dry-run", action="store_true", help="only show the changes")

    command("package", cmd_package, "build one package per app").add_argument(
        "--out", default=os.path.join(package.ROOT, "dist"), help="folder for the zip files")
    command("test", cmd_test, "run the safety tests on this computer")
    return top


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Everything after "--" belongs to the program that `run` or `container` starts.
    split = argv.index("--") if {"run", "container"} & set(argv) and "--" in argv else len(argv)
    args = parser().parse_args(argv[:split])
    args.arguments = argv[split + 1:]
    try:
        ctx = core.Context(args.state)
        return args.function(ctx, args) or 0
    except Denied as error:
        print("DENIED: " + show(error), file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled; nothing changed.", file=sys.stderr)
        return 1
    except OSError as error:
        print("DENIED: " + show(error), file=sys.stderr)
        return 1
