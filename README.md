# bilkent-mcp

Your Bilkent STARS/SRS record and Bilkent mail, from the terminal and inside Claude Code (as a local
MCP server). No browser: SRS sign-in uses the second-factor code that Bilkent emails, read over IMAP.
Read-only.

## Install with Claude Code

Paste this into Claude Code:

> Install the Bilkent MCP server from https://github.com/KaanAydinli/bilkent-mcp by following the
> "For Claude Code" section of its README.

Claude installs it and registers it, then gives you one command to run yourself in a terminal: the
login, which asks for your passwords. Start a new Claude Code session afterwards and ask, for
example, *"What is my CGPA?"* or *"Do I have new mail from my instructors?"*

## Install by hand

Needs [uv](https://docs.astral.sh/uv/) (`curl -LsSf https://astral.sh/uv/install.sh | sh`) and
Python 3.11+ (uv fetches it if missing).

```bash
uv tool install git+https://github.com/KaanAydinli/bilkent-mcp              # puts bilkent-mcp on PATH
bilkent-mcp login --id <student-id> --mail <address>@ug.bilkent.edu.tr      # sign in once, save the login
claude mcp add bilkent -s user -- "$(uv tool dir --bin)/bilkent-mcp" serve   # make it available in Claude Code
```

`login` signs in for real (you also get an SMS; ignore it, the emailed code is used), prints your
name and CGPA, and only then saves the login. Update with `uv tool upgrade bilkent-mcp`.

Uninstall:

```bash
claude mcp remove bilkent -s user
bilkent-mcp logout
uv tool uninstall bilkent-mcp
```

## Commands

```bash
bilkent-mcp login [--id <student-id>] [--mail <address>]   # sign in, print CGPA, save the login
bilkent-mcp check [--id <student-id>] [--mail <address>]   # same sign-in, saves nothing
bilkent-mcp logout                                         # delete the saved login
bilkent-mcp serve                                          # MCP server on stdio (Claude Code runs this)
```

Where values come from, first match wins: the arguments; `BILKENT_SRS_PASSWORD` /
`BILKENT_MAIL_PASSWORD`; the saved login (a saved password only for the same ID or address); a
login saved by the `webmail` terminal reader, if you use it; a prompt, hidden for passwords.
Passwords are never taken as arguments (shell history, `ps`).

## Claude Code tools

| Tool | Returns |
| ---- | ------- |
| `bilkent_status` | whether a login is saved, and the exact login command to run |
| `srs_profile` | name, CGPA and the other Academic Status fields |
| `srs_page` | text of `courses`, `exams` or `weekly_schedule` |
| `mail_folders` | mailbox folders |
| `mail_recent` | newest messages of a folder |
| `mail_search` | messages containing a text |
| `mail_read` | one message's headers, text and attachment names (not marked read) |

Without a saved login every tool answers with the login command, and the server tells Claude to
give it to you rather than ask for passwords in the chat. The first SRS question of a session signs
in (an SMS and an email code are sent; the code is read automatically; up to a few minutes); the
session then stays in memory. If that first call times out, start Claude Code with
`MCP_TOOL_TIMEOUT=300000 claude`. SRS pages are a fixed list on purpose: some SRS URLs act on a
plain GET.

## How sign-in works

Password form → SMS code page → "Try another way" → email option → waits for the code mail in
INBOX (only mail that arrives after the request) → submits it → reads *Academic Status*. Nothing is
retried, so a wrong password or code cannot trip the account lockout. On a page it does not
recognise it prints the page's form structure (field names and button labels, no values) to report
in an issue.

## Saved login

| File | Content |
| ---- | ------- |
| `~/.local/share/bilkent-mcp/secret.key` | 32 random bytes (0600) |
| `~/.config/bilkent-mcp/credentials` | nonce + XChaCha20-Poly1305 of ID, SRS password, mail address, mail password (0600) |

The key and the ciphertext are in different directories, so leaking one file (a dotfiles repo, a
backup of `~/.config`) does not leak the passwords. Anyone who can read both as your user can
decrypt them. Nothing leaves your machine except the sign-in to `signin.bilkent.edu.tr`,
`stars.bilkent.edu.tr` and `mail.bilkent.edu.tr`; what Claude reads through the tools goes to
Claude like any other tool output.

## For Claude Code

Steps for Claude when a user asks to install this:

1. Check `uv --version`. If uv is missing, ask the user before installing it
   (`curl -LsSf https://astral.sh/uv/install.sh | sh`).
2. `uv tool install git+https://github.com/KaanAydinli/bilkent-mcp` (or `uv tool upgrade bilkent-mcp`
   if it is already installed).
3. `claude mcp add bilkent -s user -- "$(uv tool dir --bin)/bilkent-mcp" serve`
4. Tell the user to run this in their own terminal, with their student ID and Bilkent mail address:
   `bilkent-mcp login --id <student-id> --mail <address>@ug.bilkent.edu.tr`
   (if `bilkent-mcp` is not on their PATH: `"$(uv tool dir --bin)/bilkent-mcp" login ...`).
   Do not run it yourself: it needs an interactive terminal for the hidden password prompts. Never
   ask for passwords in the chat.
5. Tell the user to start a new Claude Code session so the server is loaded.

## Development

```bash
git clone https://github.com/KaanAydinli/bilkent-mcp && cd bilkent-mcp
uv venv .venv && uv pip install -p .venv -e .
.venv/bin/python -m unittest discover -s tests -v
```

Tests are offline, with fabricated pages and a fake IMAP server; changes to Bilkent's pages can
break sign-in until the parser is updated.

Unofficial; not affiliated with Bilkent University. For your own account only.
