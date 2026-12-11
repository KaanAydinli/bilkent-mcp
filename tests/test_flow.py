"""Offline tests with fabricated pages; they do not prove the live Bilkent pages look like this."""

import os
import tempfile
import unittest
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_encrypt

from bilkent_mcp import webmail_login
from bilkent_mcp.mail import find_code, message_text
from bilkent_mcp.srs import FlowError, Srs, method_options, parse_profile
from bs4 import BeautifulSoup

KC = "https://signin.bilkent.edu.tr/realms/bilkent/login-actions/authenticate"

PASSWORD_PAGE = f"""<form action="{KC}?session_code=a&execution=pw" method="post">
<input id="username" name="username"><input id="password" name="password" type="password">
<input type="hidden" name="credentialId" value=""><button name="login" type="submit">Log in</button></form>"""

SMS_PAGE = f"""<p>Code sent to +90 5** *** **12</p>
<form action="{KC}?session_code=b&execution=sms" method="post">
<div data-pin-input><input type="text"><input type="text"><input type="text"><input type="text"><input type="text"></div>
<input type="hidden" name="code"><button type="submit">Verify</button></form>
<form id="kc-select-try-another-way-form" action="{KC}?session_code=b&execution=sms" method="post">
<input type="hidden" name="tryAnotherWay" value="on"><a href="#">Try another way</a></form>"""

SELECT_PAGE = f"""<form id="kc-select-credential-form" action="{KC}?session_code=c&execution=sms" method="post">
<button type="submit" name="authenticationExecution" value="exec-sms"><div>SMS</div></button>
<button type="submit" name="authenticationExecution" value="exec-mail"><div>E-posta</div></button></form>"""

SELECT_PAGE_OLD = f"""<form id="kc-select-credential-form" action="{KC}?x" method="post">
<div onclick="document.forms[0]['authenticationExecution'].value='exec-sms';document.forms[0].submit()">SMS</div>
<div onclick="document.forms[0]['authenticationExecution'].value='exec-mail';document.forms[0].submit()">Email</div>
<input type="hidden" name="authenticationExecution"></form>"""

EMAIL_PAGE = SMS_PAGE.replace("execution=sms", "execution=mail").replace(
    "+90 5** *** **12", "k***@ug.bilkent.edu.tr")

PROFILE = """<fieldset><legend>Academic Status</legend>
<table><tr><td><img src="/x"></td><td><table>
<tr><td>Example</td></tr><tr><td>Student</td></tr><tr><td>CS</td></tr>
<tr><td><input id="logoutButton" type="button"></td></tr>
</table></td></tr><tr><td colspan="2"><table>
<tr><td>CGPA</td><td>3,21</td></tr><tr><td>Standing</td><td>Honor</td></tr>
</table></td></tr></table></fieldset>"""


class Response:
    def __init__(self, url, text="", status=200, location=None):
        self.url, self.text, self.status_code = url, text, status
        self.headers = {"Location": location} if location else {}

    def raise_for_status(self):
        pass


class FakeBilkent:
    """A fake Keycloak + SRS: answers each request from the state of the sign-in."""

    def __init__(self, good_code="48213"):
        self.good_code = good_code
        self.posts = []
        self.cookies = type("C", (), {"clear": lambda self: None})()
        self.headers = {}

    def close(self):
        pass

    def request(self, method, url, data=None, **_):
        path = urlparse(url).path
        if method == "GET":
            if path == "/srs/":
                if getattr(self, "done", False):
                    return Response(url, "SRS home")
                return Response(url, "", 302, "https://signin.bilkent.edu.tr/realms/bilkent/protocol/openid-connect/auth")
            if path.endswith("/openid-connect/auth"):
                return Response(url, PASSWORD_PAGE)
            if path == "/srs/ajax/userInfo.php":
                return Response(url, PROFILE)
            raise AssertionError(url)
        execution = parse_qs(urlparse(url).query).get("execution", [""])[0]
        self.posts.append((execution, dict(data)))
        if execution == "pw":
            ok = data.get("username") == "22000000" and data.get("password") == "pw"
            return Response(url, SMS_PAGE if ok else PASSWORD_PAGE)
        if execution == "sms" and data.get("tryAnotherWay") == "on":
            return Response(url, SELECT_PAGE)
        if execution == "sms" and data.get("authenticationExecution") == "exec-mail":
            return Response(url, EMAIL_PAGE)
        if execution == "mail":
            if data.get("code") == self.good_code:
                self.done = True
                return Response(url, "", 302, "https://stars.bilkent.edu.tr/srs/")
            return Response(url, EMAIL_PAGE)
        raise AssertionError((url, data))


class FakeMailbox:
    address = "k@ug.bilkent.edu.tr"

    def __init__(self, code="48213"):
        self.code, self.marked, self.asked_length = code, False, None

    def mark(self):
        self.marked = True

    def wait_code(self, length, timeout, on_wait=None):
        assert self.marked, "the mailbox must be marked before the code is requested"
        self.asked_length = length
        return self.code


class FlowTests(unittest.TestCase):
    def srs(self, fake):
        srs = Srs(log=lambda *_: None)
        srs.session = fake
        return srs

    def test_full_email_flow(self):
        fake, mailbox = FakeBilkent(), FakeMailbox()
        srs = self.srs(fake)
        srs.login("22000000", "pw", mailbox)
        self.assertEqual([p[0] for p in fake.posts], ["pw", "sms", "sms", "mail"])
        self.assertEqual(fake.posts[2][1]["authenticationExecution"], "exec-mail")
        self.assertEqual(mailbox.asked_length, 5)
        profile = srs.profile()
        self.assertEqual((profile.name, profile.cgpa, profile.fields["Standing"]),
                         ("Example Student", Decimal("3.21"), "Honor"))

    def test_wrong_password_stops_without_retry(self):
        fake = FakeBilkent()
        with self.assertRaisesRegex(FlowError, "password was rejected"):
            self.srs(fake).login("22000000", "wrong", FakeMailbox())
        self.assertEqual(len(fake.posts), 1)

    def test_wrong_code_stops_without_retry(self):
        fake = FakeBilkent(good_code="11111")
        with self.assertRaisesRegex(FlowError, "code was rejected"):
            self.srs(fake).login("22000000", "pw", FakeMailbox(code="22222"))
        self.assertEqual(sum(1 for p in fake.posts if p[0] == "mail"), 1)

    def test_old_onclick_method_list(self):
        options = method_options(BeautifulSoup(SELECT_PAGE_OLD, "html.parser"))
        self.assertEqual([(o[1], o[2]) for o in options], [("exec-sms", "SMS"), ("exec-mail", "Email")])

    def test_unexpected_page_reports_structure(self):
        fake = FakeBilkent()
        fake.request = lambda method, url, **_: Response(KC, "<form id='odd' method='post'><input name='x'></form>")
        with self.assertRaises(FlowError) as ctx:
            self.srs(fake).login("1", "2", FakeMailbox())
        self.assertIn("form[0] id='odd'", ctx.exception.page)

    def test_profile_rejects_missing_cgpa(self):
        with self.assertRaises(RuntimeError):
            parse_profile(PROFILE.replace("CGPA", "Other"))


class MailTests(unittest.TestCase):
    def test_find_code(self):
        self.assertEqual(find_code("Your verification code is 48213.", 5), "48213")
        self.assertEqual(find_code("Sent 11.12.2026 05:30. Doğrulama kodunuz: 902114", None), "902114")
        self.assertEqual(find_code("Ref 2026 ... kod: 48213", 5), "48213")
        self.assertIsNone(find_code("Call 05321234567", 5))
        self.assertIsNone(find_code("no digits here", 5))

    def test_html_only_mail(self):
        msg = EmailMessage()
        msg.set_content("<p>Kodunuz: <b>48213</b></p>", subtype="html")
        self.assertEqual(find_code(message_text(msg), 5), "48213")


class WebmailLoginTests(unittest.TestCase):
    def test_reads_saved_login_and_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            key, creds = Path(tmp, "secret.key"), Path(tmp, "credentials")
            self.assertIsNone(webmail_login.load(key, creds))
            k, nonce = os.urandom(32), os.urandom(24)
            sealed = crypto_aead_xchacha20poly1305_ietf_encrypt(
                "k@ug.bilkent.edu.tr\0p@ss wörd".encode(), webmail_login.AAD, nonce, k)
            key.write_bytes(k)
            creds.write_bytes(webmail_login.MAGIC + nonce + sealed)
            self.assertEqual(webmail_login.load(key, creds), ("k@ug.bilkent.edu.tr", "p@ss wörd"))
            creds.write_bytes(webmail_login.MAGIC + nonce + sealed[:-1] + bytes([sealed[-1] ^ 1]))
            with self.assertRaises(RuntimeError):
                webmail_login.load(key, creds)


if __name__ == "__main__":
    unittest.main()
