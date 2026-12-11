"""Command line.

    bilkent-mcp login  [--id ID] [--mail ADDRESS]   sign in to SRS, print the CGPA, save the login
    bilkent-mcp check  [--id ID] [--mail ADDRESS]   the same sign-in, nothing saved
    bilkent-mcp logout                              delete the saved login and its key
    bilkent-mcp serve                               MCP server on stdio (for Claude Code)

Values come from, in order: the arguments; the environment for passwords (BILKENT_SRS_PASSWORD,
BILKENT_MAIL_PASSWORD); the saved login (a saved password is used only for the same ID or
address); the login saved by the `webmail` reader, for mail; a prompt (hidden for passwords).
Passwords are never taken as arguments (shell history, `ps`).
"""

import argparse
import os
import sys
from getpass import getpass

import requests

from . import store, webmail_login
from .mail import IMAP_HOST, Mailbox
from .srs import FlowError, Srs


def ask(prompt, hidden=False):
    value = getpass(prompt) if hidden else input(prompt).strip()
    if not value:
        raise RuntimeError(f"{prompt.rstrip(': ')} cannot be empty.")
    return value


def resolve(args):
    """The four login values from arguments, environment, saved logins and prompts."""
    saved = store.load()
    student_id = args.id or (saved.student_id if saved else None) or ask("Bilkent ID: ")
    srs_password = (os.environ.get("BILKENT_SRS_PASSWORD")
                    or (saved.srs_password if saved and saved.student_id == student_id else None)
                    or ask(f"SRS password for {student_id}: ", hidden=True))

    webmail = webmail_login.load()
    mail = args.mail or (saved.mail if saved else None) or (webmail[0] if webmail else None) or ask("Mail address: ")
    mail_password = os.environ.get("BILKENT_MAIL_PASSWORD")
    if not mail_password and saved and saved.mail == mail:
        mail_password = saved.mail_password
    if not mail_password and webmail and webmail[0] == mail:
        print(f"Using the mail password saved by webmail for {mail}.")
        mail_password = webmail[1]
    if not mail_password:
        mail_password = ask(f"Mail password for {mail}: ", hidden=True)
    return store.Login(student_id, srs_password, mail, mail_password)


def sign_in(args):
    """Full SRS sign-in with the emailed code; prints the profile. Returns the Login used."""
    login = resolve(args)
    with Mailbox(login.mail, login.mail_password, host=args.imap_host) as mailbox:
        print(f"Checking the mail login at {args.imap_host} ...")
        mailbox.connect()  # fail on a wrong mail password before touching SRS
        srs = Srs()
        try:
            srs.login(login.student_id, login.srs_password, mailbox, code_timeout=args.code_timeout)
            profile = srs.profile()
        finally:
            srs.close()

    print()
    print(f"Name : {profile.name}")
    print(f"CGPA : {profile.cgpa}")
    for key in ("Standing", "Class", "Department"):
        if profile.fields.get(key):
            print(f"{key:<5}: {profile.fields[key]}")
    return login


def cmd_check(args):
    sign_in(args)


def cmd_login(args):
    login = sign_in(args)
    store.save(login)
    print(f"\nSaved the login for {login.student_id} / {login.mail} (encrypted):")
    print(f"  {store.CREDENTIALS_PATH}\n  {store.KEY_PATH}")
    print("\nTo use it from Claude Code (once):")
    print("  claude mcp add bilkent -s user -- bilkent-mcp serve")


def cmd_logout(args):
    print("Saved login removed." if store.forget() else "No saved login.")


def cmd_serve(args):
    from .server import serve
    serve()


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="bilkent-mcp",
        description="Bilkent SRS and mail from the terminal and as an MCP server for Claude Code.",
        epilog="Start with: bilkent-mcp login --id <student-id> --mail <address>@ug.bilkent.edu.tr")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, fn, text in (
        ("login", cmd_login, "sign in to SRS with the emailed code, print the CGPA, save the login"),
        ("check", cmd_check, "sign in to SRS with the emailed code and print the CGPA; save nothing"),
    ):
        p = sub.add_parser(name, help=text, description=text)
        p.add_argument("--id", help="Bilkent student ID (default: saved, else asked)")
        p.add_argument("--mail", help="mailbox the code is sent to (default: saved, then webmail's, else asked)")
        p.add_argument("--imap-host", default=IMAP_HOST, help=f"IMAP server (default {IMAP_HOST})")
        p.add_argument("--code-timeout", type=int, default=180, help="seconds to wait for the code mail")
        p.set_defaults(fn=fn)
    sub.add_parser("logout", help="delete the saved login and its key").set_defaults(fn=cmd_logout)
    sub.add_parser("serve", help="run the MCP server on stdio (Claude Code starts this)").set_defaults(fn=cmd_serve)
    args = parser.parse_args(argv)

    try:
        args.fn(args)
    except FlowError as exc:
        print(f"\nStopped: {exc}", file=sys.stderr)
        if exc.page:
            print("\nPage structure (no secrets; paste this to debug):\n" + exc.page, file=sys.stderr)
        return 1
    except requests.RequestException as exc:
        print(f"\nNetwork/HTTP error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    except (RuntimeError, OSError) as exc:
        print(f"\nStopped: {exc}", file=sys.stderr)
        return 1
    except EOFError:
        print("\nStopped: no terminal to ask in. Run this command yourself in a terminal.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
