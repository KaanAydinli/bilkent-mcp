"""Browserless STARS/SRS sign-in with the second factor sent by email, and the profile (CGPA).

The sign-in is Bilkent's Keycloak (signin.bilkent.edu.tr). The flow, all plain HTML forms:

    GET stars/srs/ -> Keycloak password form -> SMS code form
      -> "Try another way" (tryAnotherWay=on) -> method list (authenticationExecution=<id>)
      -> email code form -> code read over IMAP -> redirect back to stars/srs/

Form actions carry one-time session_code/execution/tab_id values, so every step reads the
action from the page it is on. Nothing is retried: a wrong password or code stops the run,
so repeated failures cannot trip Keycloak's brute-force lockout.
"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

START_URL = "https://stars.bilkent.edu.tr/srs/"
PROFILE_PATH = "ajax/userInfo.php"
ALLOWED_HOSTS = {"signin.bilkent.edu.tr", "stars.bilkent.edu.tr"}
TIMEOUT = 25
MAX_STEPS = 10
CODE_FIELDS = ("code", "otp", "totp", "emailCode", "email_code", "emailOtp", "smsCode", "sms_code")
EMAIL_LABEL = re.compile(r"e-?\s?posta|e-?\s?mail|\bmail\b", re.I)


def text(node):
    return " ".join(node.get_text(" ", strip=True).split()) if node else ""


# --- HTTP, restricted to the two Bilkent hosts -------------------------------------------

def safe_url(url):
    parsed = urlparse(url)
    if (parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS
            or parsed.username or parsed.password or parsed.port not in (None, 443)):
        raise RuntimeError(f"Stopped: unexpected address {parsed.scheme}://{parsed.hostname}{parsed.path}")
    return url


def request(session, method, url, **kwargs):
    """Follows redirects by hand so that every hop is checked against ALLOWED_HOSTS."""
    for _ in range(10):
        safe_url(url)
        response = session.request(method, url, timeout=TIMEOUT, allow_redirects=False, **kwargs)
        response.raise_for_status()
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get("Location")
        if not location:
            raise RuntimeError("Redirect without a destination.")
        target = urljoin(url, location)
        if response.status_code in (301, 302, 303) and method == "POST":
            method = "GET"
            kwargs.pop("data", None)
        kwargs.pop("headers", None)
        url = target
    raise RuntimeError("Too many redirects.")


def form_fields(form):
    """The fields a browser would send for `form` without any user input."""
    data = {}
    for field in form.select("input[name]"):
        kind = field.get("type", "text").lower()
        if field.has_attr("disabled") or kind in ("button", "submit", "reset", "file", "image"):
            continue
        if kind in ("checkbox", "radio") and not field.has_attr("checked"):
            continue
        data[field["name"]] = field.get("value", "")
    return data


def post_form(session, response, form, fields):
    if form.get("method", "get").lower() != "post":
        raise RuntimeError("Stopped: the sign-in form is not a POST form.")
    action = urljoin(response.url, form.get("action") or response.url)
    origin = "{0.scheme}://{0.netloc}".format(urlparse(response.url))
    return request(session, "POST", action, data=fields, headers={"Referer": response.url, "Origin": origin})


# --- Recognising the Keycloak pages ------------------------------------------------------

def password_form(soup):
    return next((f for f in soup.find_all("form") if f.select_one('input[type="password"]')), None)


def username_form(soup):
    return next((f for f in soup.find_all("form")
                 if f.select_one('input[name="username"], input[autocomplete="username"]')), None)


def code_input(form):
    for name in CODE_FIELDS:
        field = form.select_one(f'input[name="{name}"]')
        if field:
            return field
    return form.select_one('input[autocomplete="one-time-code"][name]')


def code_form(soup):
    """(form, code field name, expected code length or None) for a one-time-code page."""
    for form in soup.find_all("form"):
        if form.select_one('input[type="password"]'):
            continue
        field = code_input(form)
        if field is None:
            continue
        pins = form.select("[data-pin-input] input")
        length = len(pins) if len(pins) > 1 else None
        if length is None and field.get("maxlength", "").isdigit():
            length = int(field["maxlength"])
        return form, field["name"], length
    return None


def try_another_way_form(soup):
    return next((f for f in soup.find_all("form") if f.select_one('input[name="tryAnotherWay"]')), None)


def method_options(soup):
    """[(form, execution id, label)] for a Keycloak "choose a sign-in method" page.

    Handles both templates: buttons with name=authenticationExecution (newer themes) and
    clickable elements whose onclick sets the hidden authenticationExecution field (older).
    """
    options = []
    for form in soup.find_all("form"):
        if not form.select_one('[name="authenticationExecution"]'):
            continue
        for el in form.select('button[name="authenticationExecution"][value], input[name="authenticationExecution"][value]'):
            if el.get("type", "").lower() == "hidden" and el.name == "input":
                continue
            options.append((form, el["value"], text(el) or el.get("aria-label", "")))
        for el in form.select("[onclick]"):
            match = re.search(r"authenticationExecution['\"\]\s.]*(?:value)?\s*=\s*['\"]([^'\"]+)['\"]", el["onclick"])
            if match:
                options.append((form, match.group(1), text(el)))
    return options


def page_error(soup):
    node = soup.select_one('[role="alert"], .bk-form-error, .alert-error, .kc-feedback-text, #input-error, .pf-c-alert__title')
    return text(node)[:250]


def describe(soup, url):
    """A structural summary of a page with no secrets in it, to paste when the flow breaks."""
    parsed = urlparse(url)
    lines = [f"page: {parsed.hostname}{parsed.path}", f"title: {text(soup.title)}"]
    heading = soup.find(["h1", "h2"])
    if heading:
        lines.append(f"heading: {text(heading)[:100]}")
    error = page_error(soup)
    if error:
        lines.append(f"message: {error}")
    for i, form in enumerate(soup.find_all("form")):
        action = urlparse(form.get("action", ""))
        lines.append(f"form[{i}] id={form.get('id')!r} method={form.get('method')!r} action={action.path!r}")
        for field in form.select("input, button, select, textarea"):
            name, kind = field.get("name"), field.get("type", field.name)
            shown = field.get("value") if name in ("tryAnotherWay", "authenticationExecution") else None
            label = text(field)[:60] if field.name == "button" else ""
            lines.append(f"    <{field.name} type={kind!r} name={name!r}"
                         + (f" value={shown!r}" if shown else "") + (f"> {label}" if label else ">"))
        for el in form.select("[onclick]"):
            lines.append(f"    onclick element <{el.name}> {text(el)[:60]!r}")
    return "\n".join(lines)


class SessionExpired(RuntimeError):
    pass


class FlowError(RuntimeError):
    def __init__(self, message, soup=None, url=""):
        super().__init__(message)
        self.page = describe(soup, url) if soup is not None else ""


# --- Profile -----------------------------------------------------------------------------

@dataclass
class Profile:
    name: str
    cgpa: Decimal
    fields: dict


def parse_profile(html):
    """Name, CGPA and the other label/value rows of the "Academic Status" box."""
    soup = BeautifulSoup(html, "html.parser")
    status = next((f for f in soup.select("fieldset") if f.legend and text(f.legend) == "Academic Status"), None)
    if status is None:
        raise RuntimeError("Academic Status was not found in the profile page.")
    logout = status.select_one("#logoutButton")
    identity = logout.find_parent("table") if logout else None
    rows = identity.find_all("tr") if identity else []
    name = " ".join(text(row) for row in rows[:2]).strip()
    if not name:
        raise RuntimeError("Student name was not found in Academic Status.")
    fields = {}
    for row in status.find_all("tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) == 2 and not any(c.find("table") for c in cells):
            fields[text(cells[0]).rstrip(":")] = text(cells[1])
    try:
        cgpa = Decimal(fields.get("CGPA", "").replace(",", "."))
    except InvalidOperation:
        cgpa = None
    if cgpa is None or not cgpa.is_finite():
        raise RuntimeError("CGPA is missing or invalid in Academic Status.")
    return Profile(name, cgpa, fields)


# --- The sign-in -------------------------------------------------------------------------

class Srs:
    def __init__(self, log=print):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) bilkent-mcp/0.1"})
        self.log = log

    def close(self):
        self.session.cookies.clear()
        self.session.close()

    @staticmethod
    def signed_in(response):
        parsed = urlparse(response.url)
        return (parsed.hostname == "stars.bilkent.edu.tr" and parsed.path.startswith("/srs")
                and "keycloak" not in parsed.path
                and password_form(BeautifulSoup(response.text, "html.parser")) is None)

    def login(self, username, password, mailbox, code_timeout=180):
        """Signs in, taking the second-factor code from `mailbox` (a stars_mail.Mailbox)."""
        self.log("Opening STARS ...")
        response = request(self.session, "GET", START_URL)
        sent = set()  # steps already done once; doing one twice means it was rejected
        for _ in range(MAX_STEPS):
            if self.signed_in(response):
                self.log("Signed in to SRS.")
                return
            soup = BeautifulSoup(response.text, "html.parser")

            form = password_form(soup)
            if form is not None:
                if "password" in sent:
                    raise FlowError("Bilkent ID or SRS password was rejected.", soup, response.url)
                fields = form_fields(form)
                user = form.select_one('input[name="username"], input[autocomplete="username"]')
                fields[user["name"] if user else "username"] = username
                fields[form.select_one('input[type="password"]')["name"]] = password
                sent.add("password")
                self.log("Sending Bilkent ID and password ...")
                response = post_form(self.session, response, form, fields)
                continue

            found = code_form(soup)
            if found is not None:
                form, field, length = found
                if "email-method" not in sent:
                    # The default factor (SMS) was already sent; switch to email.
                    if "try-another-way" in sent:
                        raise FlowError("'Try another way' did not lead to the method list.", soup, response.url)
                    sent.add("try-another-way")
                    self.log("SMS code page reached; choosing 'Try another way' ...")
                    other = try_another_way_form(soup)
                    if other is not None:
                        response = post_form(self.session, response, other, form_fields(other))
                    else:
                        response = post_form(self.session, response, form, {"tryAnotherWay": "on"})
                    continue
                if "code" in sent:
                    raise FlowError("The emailed code was rejected or expired.", soup, response.url)
                hint = re.search(r"[\w.*+-]+@[\w.*-]+", text(soup))
                self.log(f"Email code page reached{f' (sent to {hint.group()})' if hint else ''}; "
                         f"waiting for the mail in {mailbox.address} ...")
                code = mailbox.wait_code(length, timeout=code_timeout,
                                         on_wait=lambda: self.log("  ... no code mail yet"))
                self.log("Code found in the mail; submitting it ...")
                fields = form_fields(form)
                fields[field] = code
                sent.add("code")
                response = post_form(self.session, response, form, fields)
                continue

            options = method_options(soup)
            if options:
                if "email-method" in sent:
                    raise FlowError("The method list came back after choosing email.", soup, response.url)
                emails = [o for o in options if EMAIL_LABEL.search(o[2])]
                if len(emails) != 1:
                    raise FlowError(f"Could not pick one email option among {[o[2] for o in options]}.",
                                    soup, response.url)
                form, execution, label = emails[0]
                mailbox.mark()  # before the request that makes Bilkent send the mail
                fields = form_fields(form)
                fields["authenticationExecution"] = execution
                sent.add("email-method")
                self.log(f"Choosing '{label}' ...")
                response = post_form(self.session, response, form, fields)
                continue

            form = username_form(soup)
            if form is not None and "username" not in sent and "password" not in sent:
                fields = form_fields(form)
                fields[form.select_one('input[name="username"], input[autocomplete="username"]')["name"]] = username
                sent.add("username")
                self.log("Sending Bilkent ID ...")
                response = post_form(self.session, response, form, fields)
                continue

            raise FlowError("Unexpected page in the sign-in flow.", soup, response.url)
        raise RuntimeError("Too many sign-in steps; stopped.")

    def read(self, path):
        response = request(self.session, "GET", urljoin(START_URL, path))
        if not self.signed_in(response):
            raise SessionExpired("The SRS session has expired; sign in again.")
        return response.text

    def profile(self):
        return parse_profile(self.read(PROFILE_PATH))

    def page(self, name):
        """Visible text of one of the read-only PAGES, tables as `a | b | c` rows."""
        return page_text(self.read(PAGES[name]))


# Read-only SRS pages an agent may read. A fixed list on purpose: some SRS GET URLs act.
PAGES = {
    "courses": "ajax/home.php",
    "exams": "ajax/exam/index.php",
    "weekly_schedule": "/srs-v2/schedule/index/weekly",
}
MAX_PAGE_CHARS = 30000


def page_text(html):
    soup = BeautifulSoup(html, "html.parser")
    for node in soup.select("script, style, noscript, button, input, select, nav, header, footer"):
        node.decompose()
    for table in reversed(soup.find_all("table")):  # innermost first
        rows = []
        for row in table.find_all("tr"):
            if row.find_parent("table") is not table:
                continue
            cells = [text(c) for c in row.find_all(["td", "th"], recursive=False)]
            if any(cells):
                rows.append(" | ".join(cells))
        table.replace_with(soup.new_string("\n" + "\n".join(rows) + "\n"))
    lines = [" ".join(line.split()) for line in soup.get_text("\n").splitlines()]
    out = "\n".join(line for line in lines if line)
    return out[:MAX_PAGE_CHARS] + ("\n[... truncated]" if len(out) > MAX_PAGE_CHARS else "")
