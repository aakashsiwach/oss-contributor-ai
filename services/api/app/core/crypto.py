"""Authenticated encryption for secrets stored at rest (GitHub tokens, OAuth state).

``TOKEN_ENCRYPTION_KEY`` holds one or more comma-separated Fernet keys. The first
encrypts; all of them decrypt, so a key can be rotated by prepending a new one.
"""

import time

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


class EncryptionConfigError(ValueError):
    """Raised when TOKEN_ENCRYPTION_KEY is malformed. Never includes the key."""


class DecryptionError(Exception):
    """Raised when ciphertext is tampered with, expired, or from an unknown key."""


class TokenCipher:
    def __init__(self, keys: tuple[str, ...]) -> None:
        if not keys:
            raise EncryptionConfigError("TOKEN_ENCRYPTION_KEY must contain at least one key.")
        try:
            self._fernet = MultiFernet([Fernet(key.encode("ascii")) for key in keys])
        except (ValueError, UnicodeEncodeError) as exc:
            raise EncryptionConfigError(
                "TOKEN_ENCRYPTION_KEY must contain url-safe base64 32-byte Fernet keys."
            ) from exc

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str, *, ttl_seconds: int | None = None) -> str:
        try:
            token_bytes = ciphertext.encode("ascii")
            if ttl_seconds is not None:
                data = self._fernet.decrypt_at_time(
                    token_bytes,
                    ttl=ttl_seconds,
                    current_time=int(time.time()),
                )
            else:
                data = self._fernet.decrypt(token_bytes)
        except (InvalidToken, UnicodeEncodeError, ValueError) as exc:
            raise DecryptionError("Ciphertext is invalid or expired.") from exc
        return data.decode("utf-8")
