# bilkent-mcp

Bilkent STARS/SRS and Bilkent mail in Claude Code, as a local MCP server. No browser: the SRS
second factor is the code Bilkent emails, read over IMAP. Read-only.

## Install

Needs [uv](https://docs.astral.sh/uv/) and Claude Code.

```bash
uv tool install git+https://github.com/KaanAydinli/bilkent-mcp
claude mcp add bilkent -s user -- "$(uv tool dir --bin)/bilkent-mcp" serve
```

Open Claude Code and ask, for example, *"What is my CGPA?"*. The first time, Claude gives you the
login command to run in your terminal:

```bash
bilkent-mcp login --id <student-id> --mail <address>@ug.bilkent.edu.tr
```

It asks for your SRS and mail passwords, signs in once to check them (you also get an SMS; ignore
it), prints your CGPA and saves the login. Then ask Claude again.

## Tools

| Tool | Returns |
| ---- | ------- |
| `bilkent_status` | whether a login is saved, and the login command |
| `srs_profile` | name, CGPA, standing and other Academic Status fields |
| `srs_page` | `courses`, `exams` or `weekly_schedule` as text |
| `mail_folders`, `mail_recent`, `mail_search`, `mail_read` | your mail (reading does not mark it read) |

The first SRS question of a session signs in, which can take a few minutes (Bilkent emails the
code). If it times out, start Claude Code with `MCP_TOOL_TIMEOUT=300000 claude`.

## Commands

```bash
bilkent-mcp login  [--id ID] [--mail ADDRESS]   # sign in, print CGPA, save the login
bilkent-mcp check  [--id ID] [--mail ADDRESS]   # same, saves nothing
bilkent-mcp logout                              # delete the saved login
bilkent-mcp serve                               # the MCP server (Claude Code runs it)
```

Passwords are prompted (hidden) or read from `BILKENT_SRS_PASSWORD` / `BILKENT_MAIL_PASSWORD`,
never taken as arguments.

## Security

The login is encrypted with XChaCha20-Poly1305: the key in `~/.local/share/bilkent-mcp/secret.key`,
the ciphertext in `~/.config/bilkent-mcp/credentials` (both 0600, in different directories, so one
leaked file reveals nothing). The program only talks to `signin.bilkent.edu.tr`,
`stars.bilkent.edu.tr` and `mail.bilkent.edu.tr`. A rejected password or code is never retried, so
it cannot lock your account.

## For Claude Code

When a user asks to install this: check `uv --version` (ask before installing uv), run the two
install commands above, then tell the user to start a new Claude Code session. Once the server is
loaded, call `bilkent_status` and give the user its `login_command` to run in their own terminal.
Never run the login yourself and never ask for passwords in the chat.

## Update, uninstall, develop

```bash
uv tool upgrade bilkent-mcp
claude mcp remove bilkent -s user && bilkent-mcp logout && uv tool uninstall bilkent-mcp
git clone https://github.com/KaanAydinli/bilkent-mcp && cd bilkent-mcp \
  && uv venv .venv && uv pip install -p .venv -e . && .venv/bin/python -m unittest discover -s tests
```

Unofficial; not affiliated with Bilkent University. For your own account only.
[Apache License 2.0](LICENSE).
