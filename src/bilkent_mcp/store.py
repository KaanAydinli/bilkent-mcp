"""Saved login: student ID, SRS password, mail address and mail password, encrypted at rest.

- ~/.local/share/bilkent-mcp/secret.key : 32 random bytes, created on the first save (0600)
- ~/.config/bilkent-mcp/credentials     : MAGIC || nonce(24) || XChaCha20-Poly1305(JSON) (0600)

The key and the ciphertext sit in different directories, so leaking one of them (a dotfiles
repo, a backup of ~/.config) does not leak the passwords. Anyone who can read both files as
this user can decrypt them: this guards against single-file leaks, not a compromised account.
"""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from nacl.bindings import (crypto_aead_xchacha20poly1305_ietf_decrypt,
                           crypto_aead_xchacha20poly1305_ietf_encrypt)
from nacl.exceptions import CryptoError

MAGIC = b"BILKMCP1"
AAD = b"bilkent-mcp credentials v1"
NONCE_LEN = 24
KEY_PATH = Path.home() / ".local/share/bilkent-mcp/secret.key"
CREDENTIALS_PATH = Path.home() / ".config/bilkent-mcp/credentials"


@dataclass
class Login:
    student_id: str
    srs_password: str
    mail: str
    mail_password: str


def write_private(path, data):
    """Writes `data` with mode 0600 via a temp file and rename, so a crash leaves no half file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_key(key_path):
    try:
        key = key_path.read_bytes()
    except FileNotFoundError:
        return None
    if len(key) != 32:
        raise RuntimeError(f"{key_path} is corrupt (expected 32 bytes).")
    return key


def save(login, key_path=KEY_PATH, credentials_path=CREDENTIALS_PATH):
    key = read_key(key_path)
    if key is None:
        key = os.urandom(32)
        write_private(key_path, key)
    nonce = os.urandom(NONCE_LEN)
    plain = json.dumps(asdict(login)).encode()
    sealed = crypto_aead_xchacha20poly1305_ietf_encrypt(plain, AAD, nonce, key)
    write_private(credentials_path, MAGIC + nonce + sealed)


def load(key_path=KEY_PATH, credentials_path=CREDENTIALS_PATH):
    """The saved Login, or None when nothing is saved."""
    try:
        data = credentials_path.read_bytes()
    except FileNotFoundError:
        return None
    key = read_key(key_path)
    if key is None:
        raise RuntimeError("A saved login exists but its secret key is missing; run `bilkent-mcp login` again.")
    if len(data) < len(MAGIC) + NONCE_LEN or not data.startswith(MAGIC):
        raise RuntimeError(f"{credentials_path} is not a bilkent-mcp credentials file.")
    nonce, sealed = data[len(MAGIC):len(MAGIC) + NONCE_LEN], data[len(MAGIC) + NONCE_LEN:]
    try:
        plain = crypto_aead_xchacha20poly1305_ietf_decrypt(sealed, AAD, nonce, key)
    except CryptoError:
        raise RuntimeError("The saved login cannot be decrypted (wrong or changed secret key).")
    return Login(**json.loads(plain))


def forget(key_path=KEY_PATH, credentials_path=CREDENTIALS_PATH):
    """Deletes the saved login and its key. Returns whether anything was there."""
    removed = False
    for path in (credentials_path, key_path):
        try:
            path.unlink()
            removed = True
        except FileNotFoundError:
            pass
    return removed
