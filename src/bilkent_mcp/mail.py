"""Reads the SRS sign-in code that Bilkent emails, over IMAP (mail.bilkent.edu.tr by default)."""

import email
import email.policy
import imaplib
import re
import ssl
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

IMAP_HOST = "mail.bilkent.edu.tr"
IMAP_PORT = 993
IMAP_TIMEOUT = 30
# A code mail must come in after the mailbox was marked; this slack covers clock skew.
CLOCK_SKEW = timedelta(minutes=2)


def message_text(msg):
    """Plain text of a parsed email: the text/plain part, else the HTML part without tags."""
    plain = msg.get_body(preferencelist=("plain",))
    if plain is not None:
        return plain.get_content()
    html = msg.get_body(preferencelist=("html",))
    if html is not None:
        return BeautifulSoup(html.get_content(), "html.parser").get_text(" ")
    return ""


def find_code(text, length=None):
    """The sign-in code in a mail body: a standalone run of `length` digits (4-8 if unknown).

    Digits that are part of a longer number, a date or a time are not taken. If several
    candidates appear, the one next to a word like "code"/"kod" wins, else the first.
    """
    size = rf"{length}" if length else r"4,8"
    pattern = re.compile(rf"(?<![\d.:/-])\d{{{size}}}(?![\d.:/-]\d)")
    matches = list(pattern.finditer(text))
    if not matches:
        return None
    for match in matches:
        before = text[max(0, match.start() - 60):match.start()].casefold()
        if re.search(r"code|kod|otp|doğrulama|verification", before):
            return match.group()
    return matches[0].group()


class Mailbox:
    """Watches INBOX for the sign-in code mail.

    Call `mark()` right before asking SRS to send the code, then `wait_code()`: only mails
    that arrive after the mark are read, so an old code is never reused.
    """

    def __init__(self, address, password, host=IMAP_HOST, port=IMAP_PORT):
        self.address = address
        self.password = password
        self.host = host
        self.port = port
        self.imap = None
        self.next_uid = None
        self.marked_at = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def connect(self):
        imap = imaplib.IMAP4_SSL(self.host, self.port, ssl_context=ssl.create_default_context(),
                                 timeout=IMAP_TIMEOUT)
        try:
            imap.login(self.address, self.password)
        except imaplib.IMAP4.error:
            imap.logout()
            raise RuntimeError(f"Mail login to {self.host} was rejected: check the mail address and password.")
        self.imap = imap

    def close(self):
        if self.imap is not None:
            try:
                self.imap.logout()
            except (imaplib.IMAP4.error, OSError):
                pass
            self.imap = None

    def _uidnext(self):
        typ, data = self.imap.status("INBOX", "(UIDNEXT)")
        match = re.search(rb"UIDNEXT (\d+)", data[0] or b"") if typ == "OK" else None
        if not match:
            raise RuntimeError("The mail server did not report UIDNEXT for INBOX.")
        return int(match.group(1))

    def mark(self):
        if self.imap is None:
            self.connect()
        self.next_uid = self._uidnext()
        self.marked_at = datetime.now(timezone.utc)

    def _new_messages(self):
        """(uid, message) for every INBOX mail that arrived after mark(), newest first."""
        self.imap.select("INBOX", readonly=True)
        typ, data = self.imap.uid("SEARCH", None, f"UID {self.next_uid}:*")
        if typ != "OK":
            raise RuntimeError("IMAP search failed.")
        # "n:*" also returns the newest message when nothing is >= n, so filter again.
        uids = sorted((int(u) for u in (data[0] or b"").split() if int(u) >= self.next_uid), reverse=True)
        out = []
        for uid in uids[:20]:
            typ, parts = self.imap.uid("FETCH", str(uid), "(BODY.PEEK[])")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None) if typ == "OK" else None
            if raw:
                out.append((uid, email.message_from_bytes(raw, policy=email.policy.default)))
        return out

    def _fresh(self, msg):
        try:
            sent = parsedate_to_datetime(msg["Date"])
        except (TypeError, ValueError):
            return True
        if sent.tzinfo is None:
            sent = sent.replace(tzinfo=timezone.utc)
        return sent >= self.marked_at - CLOCK_SKEW

    def wait_code(self, length=None, timeout=180, poll=4, on_wait=None):
        if self.next_uid is None:
            raise RuntimeError("Mailbox.mark() must be called before the code is requested.")
        deadline = time.monotonic() + timeout
        seen = set()
        while True:
            for uid, msg in self._new_messages():
                if uid in seen or not self._fresh(msg):
                    continue
                seen.add(uid)
                text = f"{msg['Subject'] or ''}\n{message_text(msg)}"
                code = find_code(text, length)
                if code:
                    return code
            if time.monotonic() >= deadline:
                raise RuntimeError(f"No sign-in code arrived in {self.address} within {timeout} s.")
            if on_wait:
                on_wait()
            time.sleep(poll)
