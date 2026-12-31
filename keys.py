"""Portable key envelopes. Version 1 fixes KDF costs to bound resource use."""

import os
import re

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

MAGIC = b"SABOKEY1"


def wrap_key(passphrase, salt):
    return AESGCM(
        Argon2id(salt=salt, length=32, iterations=3, lanes=1, memory_cost=65536).derive(
            passphrase.encode("utf8")
        )
    )


def export_key(path, secret, passphrase):
    if len(passphrase) < 12 or len(secret) != 32:
        raise ValueError("Use at least 12 characters")
    salt = os.urandom(16)
    nonce = os.urandom(12)
    blob = (
        MAGIC + salt + nonce + wrap_key(passphrase, salt).encrypt(nonce, secret, MAGIC)
    )
    with path.open("xb") as out:
        out.write(blob)
        out.flush()
        os.fsync(out.fileno())
    if path.read_bytes() != blob:
        raise IOError("Recovery key write failed")


def load_key(path, passphrase):
    with path.open("rb") as stream:
        blob = stream.read(128)
    if re.fullmatch(rb"[0-9a-f]{64}", blob):
        return bytes.fromhex(blob.decode())
    if len(blob) != 84 or not blob.startswith(MAGIC):
        raise ValueError("Invalid key envelope")
    return wrap_key(passphrase, blob[8:24]).decrypt(blob[24:36], blob[36:], MAGIC)
