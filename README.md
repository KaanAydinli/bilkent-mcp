# bilkent-mcp

Browserless sign-in to Bilkent STARS/SRS, with the second-factor code taken from email over IMAP.
The goal is an MCP server so an agent can read SRS and mail; for now there is one check command.

## Setup

```bash
~/.local/bin/uv venv .venv
~/.local/bin/uv pip install -p .venv -e .
```

## Check that sign-in works

```bash
.venv/bin/bilkent-mcp check --id <student-id> --mail <address>@ug.bilkent.edu.tr
```

It asks for the SRS password and the mail password (hidden), or reads them from
`BILKENT_SRS_PASSWORD` and `BILKENT_MAIL_PASSWORD`. Passwords are never taken as arguments
(shell history, `ps`). Without `--mail`, the login saved by the `webmail` reader
(*Remember me*) is used if there is one.

What it does: password form → SMS code page (Bilkent sends an SMS here; it is not used) →
"Try another way" → email option → waits for the code mail in INBOX (only mails that arrive
after the request) → submits it → reads *Academic Status* → prints name and CGPA.

Nothing is retried: a rejected password or code stops the run, so it cannot trip the
account lockout. When a page is not recognised it prints the page's form structure (field
names and button labels, no values or secrets) to debug with.

Nothing is saved: no cookies, no passwords.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Offline, with fabricated pages. They do not prove the live pages after the password step look
like this; only a real run does.
