"""Saved login: student ID, SRS password, mail address and mail password, encrypted at rest.

The ciphertext, MAGIC || nonce(24) || XChaCha20-Poly1305(JSON), goes to a file; the random 32-byte
key is kept apart from it:

| OS      | ciphertext                                              | key                                       |
| ------- | ------------------------------------------------------- | ----------------------------------------- |
| macOS   | ~/Library/Application Support/bilkent-mcp/credentials   | Keychain item "bilkent-mcp" / "secret-key" |
| Linux   | ~/.config/bilkent-mcp/credentials                       | ~/.local/share/bilkent-mcp/secret.key     |
| Windows | %APPDATA%\\bilkent-mcp\\credentials                       | %LOCALAPPDATA%\\bilkent-mcp\\secret.key     |

On macOS other apps get a Keychain prompt before they can read the key. Windows and Linux have no
per-app protection for secrets, so there both files are private to the user (0600, or the
profile's ACL on Windows) and sit in different directories: a leak of one place (a dotfiles repo,
a backup, a roaming profile) does not reveal the passwords. Anyone who can read both as this user
can decrypt them.
"""

import base64
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from nacl.bindings import (crypto_aead_xchacha20poly1305_ietf_decrypt,
                           crypto_aead_xchacha20poly1305_ietf_encrypt)
from nacl.exceptions import CryptoError

APP = "bilkent-mcp"
MAGIC = b"BILKMCP1"
AAD = b"bilkent-mcp credentials v1"
NONCE_LEN = 24
KEYCHAIN_SERVICE = APP
KEYCHAIN_ACCOUNT = "secret-key"


@dataclass
class Login:
    student_id: str
    srs_password: str
    mail: str
    mail_password: str


# --- Where the key lives -----------------------------------------------------------------

class FileKey:
    def __init__(self, path):
        self.path = Path(path)

    def __str__(self):
        return str(self.path)

    def read(self):
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            return None

    def write(self, key):
        write_private(self.path, key)

    def delete(self):
        try:
            self.path.unlink()
            return True
        except FileNotFoundError:
            return False


class KeychainKey:
    """The key in the macOS Keychain, base64-encoded (the keyring API stores text)."""

    def __init__(self, backend=None):
        self._backend = backend

    def __str__(self):
        return f'macOS Keychain item "{KEYCHAIN_SERVICE}" / "{KEYCHAIN_ACCOUNT}"'

    @property
    def backend(self):
        if self._backend is None:
            from keyring.backends.macOS import Keyring
            self._backend = Keyring()
        return self._backend

    def read(self):
        from keyring.errors import KeyringError
        try:
            value = self.backend.get_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT)
        except KeyringError as exc:
            raise RuntimeError(f"Reading the secret key from the Keychain failed: {exc}")
        return None if value is None else base64.b64decode(value)

    def write(self, key):
        from keyring.errors import KeyringError
        try:
            self.backend.set_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT, base64.b64encode(key).decode())
        except KeyringError as exc:
            raise RuntimeError(f"Saving the secret key to the Keychain failed: {exc}")

    def delete(self):
        from keyring.errors import KeyringError, PasswordDeleteError
        if self.read() is None:
            return False
        try:
            self.backend.delete_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT)
        except (PasswordDeleteError, KeyringError) as exc:
            raise RuntimeError(f"Removing the secret key from the Keychain failed: {exc}")
        return True


@dataclass
class Location:
    key: object  # FileKey or KeychainKey
    credentials: Path


def _xdg(name, default):
    value = os.environ.get(name)
    return Path(value) if value and os.path.isabs(value) else Path.home() / default


def default_location(platform=sys.platform):
    if platform == "darwin":
        return Location(KeychainKey(), Path.home() / "Library/Application Support" / APP / "credentials")
    if platform == "win32":
        roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        return Location(FileKey(local / APP / "secret.key"), roaming / APP / "credentials")
    return Location(FileKey(_xdg("XDG_DATA_HOME", ".local/share") / APP / "secret.key"),
                    _xdg("XDG_CONFIG_HOME", ".config") / APP / "credentials")


def legacy_location():
    """Where version 0.1.0 saved the login on every OS."""
    return Location(FileKey(Path.home() / ".local/share" / APP / "secret.key"),
                    Path.home() / ".config" / APP / "credentials")


# --- Files -------------------------------------------------------------------------------

def write_private(path, data):
    """Writes `data` readable only by this user, via a temp file and rename (no half files)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(path.parent, 0o700)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# --- Save / load / forget ----------------------------------------------------------------

def _key(location, create):
    key = location.key.read()
    if key is None:
        if not create:
            return None
        key = os.urandom(32)
        location.key.write(key)
    if len(key) != 32:
        raise RuntimeError(f"The secret key in {location.key} is corrupt (expected 32 bytes).")
    return key


def _save_at(login, location):
    key = _key(location, create=True)
    nonce = os.urandom(NONCE_LEN)
    sealed = crypto_aead_xchacha20poly1305_ietf_encrypt(json.dumps(asdict(login)).encode(), AAD, nonce, key)
    write_private(location.credentials, MAGIC + nonce + sealed)


def _load_at(location):
    try:
        data = location.credentials.read_bytes()
    except FileNotFoundError:
        return None
    key = _key(location, create=False)
    if key is None:
        raise RuntimeError("A saved login exists but its secret key is missing; run `bilkent-mcp login` again.")
    if len(data) < len(MAGIC) + NONCE_LEN or not data.startswith(MAGIC):
        raise RuntimeError(f"{location.credentials} is not a bilkent-mcp credentials file.")
    nonce, sealed = data[len(MAGIC):len(MAGIC) + NONCE_LEN], data[len(MAGIC) + NONCE_LEN:]
    try:
        plain = crypto_aead_xchacha20poly1305_ietf_decrypt(sealed, AAD, nonce, key)
    except CryptoError:
        raise RuntimeError("The saved login cannot be decrypted (wrong or changed secret key).")
    return Login(**json.loads(plain))


def _forget_at(location):
    removed = False
    try:
        location.credentials.unlink()
        removed = True
    except FileNotFoundError:
        pass
    return location.key.delete() or removed


def _same(a, b):
    return a.credentials == b.credentials and str(a.key) == str(b.key)


def save(login, location=None):
    _save_at(login, location or default_location())


def load(location=None, legacy=None):
    """The saved Login, or None. A login saved by 0.1.0 in another place is moved here first.

    The move from the 0.1.0 place happens only for the default location, or when `legacy` is
    given, so a caller with its own location never touches the real saved login."""
    if location is None:
        location = default_location()
        legacy = legacy or legacy_location()
    login = _load_at(location)
    if login is None and legacy is not None and not _same(location, legacy) and legacy.credentials.exists():
        login = _load_at(legacy)
        if login is not None:
            _save_at(login, location)
            _forget_at(legacy)
    return login


def forget(location=None, legacy=None):
    """Deletes the saved login and its key (and any 0.1.0 leftovers). Returns whether any was there."""
    if location is None:
        location = default_location()
        legacy = legacy or legacy_location()
    removed = _forget_at(location)
    if legacy is not None and not _same(location, legacy):
        removed = _forget_at(legacy) or removed
    return removed


def describe(location=None):
    location = location or default_location()
    return f"{location.credentials}\n  key: {location.key}"
