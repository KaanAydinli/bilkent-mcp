"""Reads the login that the `webmail` terminal reader saved with "Remember me".

Format (written by webmail's src/store.rs, read-only here):
- ~/.local/share/webmail/secret.key : 32 random bytes
- ~/.config/webmail/credentials     : b"WEBMAIL1" || nonce(24) || XChaCha20-Poly1305(email \\0 password),
                                      associated data b"webmail credentials v1"
"""

from pathlib import Path

from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_decrypt
from nacl.exceptions import CryptoError

MAGIC = b"WEBMAIL1"
AAD = b"webmail credentials v1"
NONCE_LEN = 24
KEY_PATH = Path.home() / ".local/share/webmail/secret.key"
CREDENTIALS_PATH = Path.home() / ".config/webmail/credentials"


def load(key_path=KEY_PATH, credentials_path=CREDENTIALS_PATH):
    """(email, password) from webmail's saved login, or None when nothing is saved."""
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
