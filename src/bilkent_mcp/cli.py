"""`bilkent-mcp check`: sign in to SRS with the code from email and print the CGPA.

Passwords never go on the command line (shell history, `ps`): they come from the environment
(BILKENT_SRS_PASSWORD, BILKENT_MAIL_PASSWORD) or a hidden prompt. If --mail is left out and the
`webmail` reader has a saved login, that mailbox is used.
"""

import argparse
import os
import sys
from getpass import getpass

import requests

from . import webmail_login
from .mail import IMAP_HOST, Mailbox
from .srs import FlowError, Srs


def secret(env, prompt):
    value = os.environ.get(env) or getpass(prompt)
    if not value:
        raise RuntimeError(f"{prompt.rstrip(': ')} cannot be empty.")
    return value


def mail_login(address):
    if address:
        return address, secret("BILKENT_MAIL_PASSWORD", f"Mail password for {address}: ")
    saved = webmail_login.load()
    if saved:
        print(f"Using the mail login saved by webmail ({saved[0]}).")
        return saved
    address = input("Mail address: ").strip()
    if not address:
        raise RuntimeError("Mail address cannot be empty.")
    return address, secret("BILKENT_MAIL_PASSWORD", f"Mail password for {address}: ")


def check(args):
    student_id = args.id or input("Bilkent ID: ").strip()
    srs_password = secret("BILKENT_SRS_PASSWORD", "SRS password: ")
    address, mail_password = mail_login(args.mail)

    with Mailbox(address, mail_password, host=args.imap_host) as mailbox:
        print(f"Checking the mail login at {args.imap_host} ...")
        mailbox.connect()  # fail on a wrong mail password before touching SRS
        srs = Srs()
        try:
            srs.login(student_id, srs_password, mailbox, code_timeout=args.code_timeout)
            profile = srs.profile()
        finally:
            srs.close()

    print()
    print(f"Name : {profile.name}")
    print(f"CGPA : {profile.cgpa}")
    for key in ("Standing", "Class", "Department"):
        if profile.fields.get(key):
            print(f"{key:<5}: {profile.fields[key]}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="bilkent-mcp")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check", help="sign in to SRS with the emailed code and print the CGPA")
    p.add_argument("--id", help="Bilkent student ID (asked if left out)")
    p.add_argument("--mail", help="mailbox the code is sent to (default: webmail's saved login, else asked)")
    p.add_argument("--imap-host", default=IMAP_HOST, help=f"IMAP server (default {IMAP_HOST})")
    p.add_argument("--code-timeout", type=int, default=180, help="seconds to wait for the code mail")
    args = parser.parse_args(argv)

    try:
        check(args)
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
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
