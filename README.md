# bilkent-mcp

Browserless access to Bilkent STARS/SRS and Bilkent mail, as a command line and as a local MCP
server for Claude Code. SRS sign-in uses the second-factor code sent by email, read over IMAP.
Read-only.

## Setup

```bash
~/.local/bin/uv venv .venv
~/.local/bin/uv pip install -p .venv -e .
```

## Commands

```bash
.venv/bin/bilkent-mcp login [--id <student-id>] [--mail <address>]   # sign in, print CGPA, save the login
.venv/bin/bilkent-mcp check [--id <student-id>] [--mail <address>]   # same sign-in, saves nothing
.venv/bin/bilkent-mcp logout                                         # delete the saved login
.venv/bin/bilkent-mcp serve                                          # MCP server on stdio
```

`login` and `check` take the same arguments and do the same full sign-in; `login` saves the four
values (ID, SRS password, mail address, mail password) only if the sign-in succeeded.

Where values come from, first match wins: the arguments; `BILKENT_SRS_PASSWORD` /
`BILKENT_MAIL_PASSWORD`; the saved login (a saved password only for the same ID or address); the
login saved by the `webmail` reader (*Remember me*), for mail; a prompt, hidden for passwords.
Passwords are never taken as arguments (shell history, `ps`).

The sign-in: password form → SMS code page (Bilkent sends an SMS here; it is not used) → "Try
another way" → email option → waits for the code mail in INBOX (only mail that arrives after the
request) → submits it → reads *Academic Status*. Nothing is retried, so a wrong password or code
cannot trip the account lockout. On a page it does not recognise it prints the page's form
structure (field names and button labels, no values) to debug with.

## Saved login

| File | Content |
| ---- | ------- |
| `~/.local/share/bilkent-mcp/secret.key` | 32 random bytes (0600) |
| `~/.config/bilkent-mcp/credentials` | nonce + XChaCha20-Poly1305 of the four values (0600) |

The key and the ciphertext are in different directories, so leaking one file (a dotfiles repo, a
backup of `~/.config`) does not leak the passwords. Anyone who can read both as your user can
decrypt them.

## Claude Code

```bash
claude mcp add bilkent -s user -- ~/bilkent-mcp/.venv/bin/bilkent-mcp serve
```

| Tool | What it returns |
| ---- | --------------- |
| `srs_profile` | name, CGPA and the other Academic Status fields |
| `srs_page` | text of `courses`, `exams` or `weekly_schedule` |
| `mail_folders` | mailbox folders |
| `mail_recent` | newest messages of a folder |
| `mail_search` | messages containing a text |
| `mail_read` | one message's headers, text and attachment names (not marked read) |

The server uses the saved login. The first SRS tool call signs in (an SMS and an email code are
sent; the email code is read automatically; up to a few minutes); the session then stays in the
server's memory until it expires, and is renewed once on expiry. SRS pages are a fixed list on
purpose: some SRS URLs act on a plain GET.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Offline, with fabricated pages and a fake IMAP server. They do not prove the live pages after the
password step look like this; only a real run does.
