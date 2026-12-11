"""MCP server (stdio) for Claude Code: read-only access to SRS and Bilkent mail.

Uses the login saved by `bilkent-mcp login`. The SRS session lives in this process's memory;
the first SRS tool call signs in (Bilkent sends an SMS and an email code; the email code is read
automatically), later calls reuse the session, and an expired session is signed in again once.
stdout is the MCP channel, so progress goes to stderr.
"""

import os
import shutil
import sys
import threading
from typing import Literal

from mcp.server.fastmcp import FastMCP

from . import store
from .mail import Mailbox
from .srs import PAGES, FlowError, SessionExpired, Srs

def command():
    """How the user runs this program in a terminal: `bilkent-mcp` if that is on PATH and is this
    program, else the absolute path of this program."""
    me = os.path.abspath(sys.argv[0])
    on_path = shutil.which("bilkent-mcp")
    if on_path and os.path.realpath(on_path) == os.path.realpath(me):
        return "bilkent-mcp"
    return me if os.path.basename(me) == "bilkent-mcp" else "bilkent-mcp"


def login_command():
    return f"{command()} login --id <student-id> --mail <address>@ug.bilkent.edu.tr"


INSTRUCTIONS = """Read-only access to the user's Bilkent STARS/SRS record and Bilkent mail.

Call bilkent_status first. If it reports no saved login, give the user its `login_command` and
ask them to run it in their own terminal: it prompts for the SRS and mail passwords with hidden
input and signs in once to check them. Never ask for passwords in the chat and never run the
login command yourself (it needs an interactive terminal). After the user has logged in, the
other tools work without restarting.

The first SRS tool call of a session signs in to SRS: Bilkent sends the user an SMS (unused) and
an email code that is read automatically; this can take a few minutes. Mail tools do not need it."""

mcp = FastMCP("bilkent", instructions=INSTRUCTIONS)
_srs_lock = threading.Lock()
_mail_lock = threading.Lock()
_state = {"srs": None, "mail": None}


def log(message):
    print(message, file=sys.stderr, flush=True)


def saved_login():
    login = store.load()
    if login is None:
        raise RuntimeError("No saved login. Ask the user to run this in their own terminal (it asks "
                           f"for the passwords; do not run it yourself): {login_command()}")
    return login


def with_srs(fn):
    with _srs_lock:
        for _ in range(2):
            srs = _state["srs"]
            if srs is None:
                login = saved_login()
                srs = Srs(log=log)
                try:
                    with Mailbox(login.mail, login.mail_password) as box:
                        box.connect()
                        srs.login(login.student_id, login.srs_password, box)
                except FlowError as exc:
                    srs.close()
                    raise RuntimeError(f"{exc}\n\nPage structure:\n{exc.page}" if exc.page else str(exc))
                except Exception:
                    srs.close()
                    raise
                _state["srs"] = srs
            try:
                return fn(srs)
            except SessionExpired:
                srs.close()
                _state["srs"] = None
        raise RuntimeError("The SRS session expired right after signing in.")


def with_mail(fn):
    with _mail_lock:
        if _state["mail"] is None:
            login = saved_login()
            box = Mailbox(login.mail, login.mail_password)
            box.connect()
            _state["mail"] = box
        return fn(_state["mail"])


def clamp(limit):
    return max(1, min(int(limit), 50))


@mcp.tool()
def bilkent_status() -> dict:
    """Whether a login is saved (student ID and mail address, never passwords) and the command the
    user must run in their own terminal to log in or change it. Call this first."""
    try:
        login = store.load()
    except RuntimeError as exc:
        return {"logged_in": False, "problem": str(exc), "login_command": login_command()}
    status = {"logged_in": login is not None, "login_command": login_command(),
              "logout_command": f"{command()} logout",
              "srs_session_open": _state["srs"] is not None}
    if login is not None:
        status.update(student_id=login.student_id, mail=login.mail)
    return status


@mcp.tool()
def srs_profile() -> dict:
    """The student's SRS Academic Status: name, CGPA, standing, class and the other listed fields.

    The first SRS call of a session signs in, which sends an SMS and an email code (the email code
    is read automatically) and can take up to a few minutes.
    """
    profile = with_srs(lambda srs: srs.profile())
    return {"name": profile.name, "cgpa": str(profile.cgpa), "fields": profile.fields}


@mcp.tool()
def srs_page(page: Literal["courses", "exams", "weekly_schedule"]) -> str:
    """Text of a read-only SRS page (tables as `a | b | c` rows): the current courses, the
    scheduled exams, or the weekly schedule. Signs in first if needed (see srs_profile)."""
    return with_srs(lambda srs: srs.page(page))


@mcp.tool()
def mail_folders() -> list[dict]:
    """The Bilkent mailbox folders: `name` (use it in other mail tools) and `display`."""
    return with_mail(lambda box: box.folders())


@mcp.tool()
def mail_recent(folder: str = "INBOX", limit: int = 20) -> list[dict]:
    """Newest messages of a folder, newest first: uid, date, from, subject, seen. limit <= 50."""
    return with_mail(lambda box: box.recent(folder, clamp(limit)))


@mcp.tool()
def mail_search(query: str, folder: str = "INBOX", limit: int = 20) -> list[dict]:
    """Messages whose headers or text contain `query`, newest first. limit <= 50."""
    return with_mail(lambda box: box.search(query, folder, clamp(limit)))


@mcp.tool()
def mail_read(uid: int, folder: str = "INBOX") -> dict:
    """One message by uid: headers, plain text and attachment names. Does not mark it read."""
    return with_mail(lambda box: box.read(uid, folder))


def serve():
    assert set(PAGES) == {"courses", "exams", "weekly_schedule"}
    try:
        mcp.run()
    finally:
        if _state["srs"] is not None:
            _state["srs"].close()
        if _state["mail"] is not None:
            _state["mail"].close()
