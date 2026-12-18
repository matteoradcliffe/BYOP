"""Authenticated encryption for private, portable backup files."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import pbkdf2_hmac, sha256
import os
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


# Format v1: version marker, salt, nonce, ciphertext, full GCM tag.
# The marker, salt, and nonce are all authenticated with the ciphertext.
_VERSION_MARKER = b"PersonalOpsBackup\x01"
_SALT_BYTES = 16
_NONCE_BYTES = 12
_TAG_BYTES = 16
_HEADER_BYTES = len(_VERSION_MARKER) + _SALT_BYTES + _NONCE_BYTES
_KDF_ITERATIONS = 600_000
_CHUNK_BYTES = 1024 * 1024
_MAX_PLAINTEXT_BYTES = (1 << 36) - 32
_INVALID_BACKUP = "The backup is damaged or the passphrase is incorrect."


def _key(passphrase: str, salt: bytes) -> bytes:
    if not isinstance(passphrase, str) or not passphrase:
        raise ValueError("Enter a backup passphrase.")
    return pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, _KDF_ITERATIONS, dklen=32)


def _private_file(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


@contextmanager
def _new_output(path: Path) -> Iterator[BinaryIO]:
    handle = open(path, "xb", opener=_private_file)
    try:
        with handle:
            yield handle
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def encrypt_backup(source: Path, destination: Path, passphrase: str) -> None:
    """Encrypt a file into a new destination without buffering it in memory."""
    salt = os.urandom(_SALT_BYTES)
    nonce = os.urandom(_NONCE_BYTES)
    header = _VERSION_MARKER + salt + nonce
    encryptor = Cipher(algorithms.AES(_key(passphrase, salt)), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(header)

    with source.open("rb") as data, _new_output(destination) as output:
        output.write(header)
        size = 0
        while chunk := data.read(_CHUNK_BYTES):
            size += len(chunk)
            if size > _MAX_PLAINTEXT_BYTES:
                raise ValueError("The backup exceeds the encryption format size limit.")
            output.write(encryptor.update(chunk))
        output.write(encryptor.finalize())
        output.write(encryptor.tag)


def decrypt_backup(source: Path, destination: Path, passphrase: str) -> str:
    """Decrypt to a private staging file and return the authenticated archive's SHA-256."""
    with source.open("rb") as data:
        header = data.read(_HEADER_BYTES)
        if len(header) != _HEADER_BYTES or not header.startswith(_VERSION_MARKER):
            raise ValueError(_INVALID_BACKUP)
        salt = header[len(_VERSION_MARKER):-_NONCE_BYTES]
        nonce = header[-_NONCE_BYTES:]
        remaining = data.seek(0, os.SEEK_END) - _HEADER_BYTES - _TAG_BYTES
        if not 0 <= remaining <= _MAX_PLAINTEXT_BYTES:
            raise ValueError(_INVALID_BACKUP)
        data.seek(_HEADER_BYTES + remaining)
        tag = data.read(_TAG_BYTES)
        if len(tag) != _TAG_BYTES:
            raise ValueError(_INVALID_BACKUP)
        data.seek(_HEADER_BYTES)

        decryptor = Cipher(algorithms.AES(_key(passphrase, salt)), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(header)
        digest = sha256(header)
        with _new_output(destination) as output:
            while remaining:
                chunk = data.read(min(remaining, _CHUNK_BYTES))
                if not chunk:
                    raise ValueError(_INVALID_BACKUP)
                remaining -= len(chunk)
                digest.update(chunk)
                output.write(decryptor.update(chunk))
            try:
                output.write(decryptor.finalize())
            except InvalidTag:
                raise ValueError(_INVALID_BACKUP) from None
        digest.update(tag)
        return digest.hexdigest()
