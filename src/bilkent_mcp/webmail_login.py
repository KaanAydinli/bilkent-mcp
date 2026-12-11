"""Reads the login that the `webmail` terminal reader saved with "Remember me" (read-only).

webmail keeps MAGIC || nonce(24) || XChaCha20-Poly1305(email \\0 password) in a file and the 32-byte
key apart from it:

| OS      | ciphertext                                    | key                                 |
| ------- | --------------------------------------------- | ----------------------------------- |
| Linux   | ~/.config/webmail/credentials                 | ~/.local/share/webmail/secret.key   |
| Windows | %APPDATA%\\webmail\\credentials               | %LOCALAPPDATA%\\webmail\\secret.key |
| macOS   | webmail's Keychain item                       | (not read: the Keychain keeps it to webmail) |

On macOS this module does not try webmail's Keychain item: that item belongs to webmail, and
reading it from here is exactly what the Keychain is there to prevent.
"""

import os
import sys
from pathlib import Path

from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_decrypt
from nacl.exceptions import CryptoError

MAGIC = b"WEBMAIL1"
AAD = b"webmail credentials v1"
NONCE_LEN = 24


def default_paths(platform=sys.platform):
    """(key file, credentials file) of webmail on this OS, or None where the key is not a file."""
    home = Path.home()
    if platform == "darwin":
        return None
    if platform == "win32":
        roaming = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
        return local / "webmail/secret.key", roaming / "webmail/credentials"
    xdg = lambda name, default: Path(os.environ[name]) if os.path.isabs(os.environ.get(name, "")) else home / default
    return (xdg("XDG_DATA_HOME", ".local/share") / "webmail/secret.key",
            xdg("XDG_CONFIG_HOME", ".config") / "webmail/credentials")


def load(key_path=None, credentials_path=None):
    """(email, password) from webmail's saved login, or None when nothing is saved (or on macOS)."""
    if key_path is None or credentials_path is None:
        paths = default_paths()
        if paths is None:
            return None
        key_path, credentials_path = paths
    try:
        data = credentials_path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        key = key_path.read_bytes()
    except FileNotFoundError:
        raise RuntimeError("webmail's saved login exists but its secret key is missing.")
    if len(key) != 32:
        raise RuntimeError(f"{key_path} is corrupt (expected 32 bytes).")
    if len(data) < len(MAGIC) + NONCE_LEN or not data.startswith(MAGIC):
        raise RuntimeError(f"{credentials_path} is not a webmail credentials file.")
    nonce = data[len(MAGIC):len(MAGIC) + NONCE_LEN]
    sealed = data[len(MAGIC) + NONCE_LEN:]
    try:
        plain = crypto_aead_xchacha20poly1305_ietf_decrypt(sealed, AAD, nonce, key)
    except CryptoError:
        raise RuntimeError("webmail's saved login cannot be decrypted (wrong or changed secret key).")
    email, sep, password = plain.decode("utf-8").partition("\0")
    if not sep:
        raise RuntimeError("webmail's saved login is malformed.")
    return email, password
