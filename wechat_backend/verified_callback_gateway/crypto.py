"""WeChat callback AES-CBC message framing.

The platform's encoding key is an AES-256 key. Messages use a 16-byte random
prefix, a four-byte unsigned network-order message length, the message, and the
configured recipient ID, then PKCS#7 padding to a 32-byte boundary.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import os
import re
import struct
from typing import Final

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


_BLOCK_SIZE_BYTES: Final = 16
_PAD_BLOCK_SIZE_BITS: Final = 256
_FRAME_HEADER_SIZE: Final = 16 + 4
_MAX_CIPHERTEXT_BYTES: Final = 4 * 1024 * 1024
_KEY_PATTERN: Final = re.compile(r"^[A-Za-z0-9+/]{43}=?$")


class WeChatCryptoError(ValueError):
    """Base class for invalid configuration or encrypted callback data."""


class InvalidEncodingKey(WeChatCryptoError):
    """The EncodingAESKey is not a canonical 256-bit platform key."""


class InvalidCiphertext(WeChatCryptoError):
    """The base64 or AES-CBC ciphertext is malformed or unauthentic."""


class InvalidFrame(WeChatCryptoError):
    """The decrypted bytes do not contain a complete WeChat message frame."""


class RecipientMismatch(WeChatCryptoError):
    """The decrypted frame is addressed to another configured recipient."""


def _decode_key(encoding_aes_key: str) -> bytes:
    if not isinstance(encoding_aes_key, str) or not _KEY_PATTERN.fullmatch(
        encoding_aes_key
    ):
        raise InvalidEncodingKey("EncodingAESKey must be 43 base64 characters")
    encoded = encoding_aes_key if encoding_aes_key.endswith("=") else encoding_aes_key + "="
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidEncodingKey("EncodingAESKey is not valid base64") from exc
    if len(key) != 32 or base64.b64encode(key).decode("ascii") != encoded:
        raise InvalidEncodingKey("EncodingAESKey must canonically encode 32 bytes")
    return key


class WeChatCrypto:
    """Encrypt and decrypt callback messages for one configured recipient."""

    def __init__(
        self,
        encoding_aes_key: str,
        recipient_id: str,
        *,
        max_message_bytes: int = 2 * 1024 * 1024,
    ) -> None:
        if not isinstance(recipient_id, str) or not recipient_id:
            raise ValueError("recipient_id must be a non-empty string")
        try:
            recipient = recipient_id.encode("utf-8", "strict")
        except UnicodeError as exc:
            raise ValueError("recipient_id must be valid UTF-8") from exc
        if b"\x00" in recipient:
            raise ValueError("recipient_id cannot contain NUL")
        if len(recipient) > 1024:
            raise ValueError("recipient_id exceeds the 1024-byte protocol bound")
        if (
            isinstance(max_message_bytes, bool)
            or not isinstance(max_message_bytes, int)
            or max_message_bytes < 0
        ):
            raise ValueError("max_message_bytes must be a non-negative integer")
        if max_message_bytes > 0xFFFFFFFF:
            raise ValueError("max_message_bytes exceeds the protocol frame limit")
        padded_frame_size = ((20 + max_message_bytes + len(recipient) + 31) // 32) * 32
        if padded_frame_size > _MAX_CIPHERTEXT_BYTES:
            raise ValueError("max_message_bytes exceeds the configured ciphertext bound")
        self._key = _decode_key(encoding_aes_key)
        self._recipient = recipient
        self._max_message_bytes = max_message_bytes

    @property
    def recipient_id(self) -> str:
        return self._recipient.decode("utf-8")

    def encrypt(self, message: bytes | str) -> str:
        """Return a canonical base64 ciphertext for a message payload."""
        if isinstance(message, str):
            message_bytes = message.encode("utf-8")
        elif isinstance(message, bytes):
            message_bytes = message
        else:
            raise TypeError("message must be bytes or str")
        if len(message_bytes) > self._max_message_bytes:
            raise InvalidFrame("message exceeds configured size limit")

        frame = (
            os.urandom(16)
            + struct.pack("!I", len(message_bytes))
            + message_bytes
            + self._recipient
        )
        padder = padding.PKCS7(_PAD_BLOCK_SIZE_BITS).padder()
        padded = padder.update(frame) + padder.finalize()
        encryptor = Cipher(
            algorithms.AES(self._key), modes.CBC(self._key[:_BLOCK_SIZE_BYTES])
        ).encryptor()
        ciphertext = encryptor.update(padded) + encryptor.finalize()
        return base64.b64encode(ciphertext).decode("ascii")

    def decrypt(self, ciphertext: str | bytes) -> bytes:
        """Validate/decrypt base64 ciphertext and enforce recipient binding."""
        if isinstance(ciphertext, str):
            try:
                encoded = ciphertext.encode("ascii", "strict")
            except UnicodeError as exc:
                raise InvalidCiphertext("ciphertext must be ASCII base64") from exc
        elif isinstance(ciphertext, bytes):
            encoded = ciphertext
        else:
            raise TypeError("ciphertext must be bytes or str")
        if not encoded or len(encoded) > ((_MAX_CIPHERTEXT_BYTES + 2) // 3) * 4:
            raise InvalidCiphertext("ciphertext is empty or exceeds size limit")
        try:
            encrypted = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise InvalidCiphertext("ciphertext is not valid base64") from exc
        if (
            not encrypted
            or len(encrypted) % _BLOCK_SIZE_BYTES
            or base64.b64encode(encrypted) != encoded
        ):
            raise InvalidCiphertext("ciphertext has invalid canonical encoding or length")

        decryptor = Cipher(
            algorithms.AES(self._key), modes.CBC(self._key[:_BLOCK_SIZE_BYTES])
        ).decryptor()
        padded = decryptor.update(encrypted) + decryptor.finalize()
        unpadder = padding.PKCS7(_PAD_BLOCK_SIZE_BITS).unpadder()
        try:
            frame = unpadder.update(padded) + unpadder.finalize()
        except ValueError as exc:
            raise InvalidCiphertext("ciphertext has invalid PKCS#7 padding") from exc

        if len(frame) < _FRAME_HEADER_SIZE + len(self._recipient):
            raise InvalidFrame("decrypted frame is truncated")
        message_length = struct.unpack("!I", frame[16:20])[0]
        if message_length > self._max_message_bytes:
            raise InvalidFrame("decrypted message exceeds configured size limit")
        message_end = _FRAME_HEADER_SIZE + message_length
        if message_end > len(frame):
            raise InvalidFrame("decrypted frame declares an oversized message")
        received_recipient = frame[message_end:]
        if not hmac.compare_digest(received_recipient, self._recipient):
            raise RecipientMismatch("encrypted callback recipient does not match")
        return frame[_FRAME_HEADER_SIZE:message_end]


def encrypt_message(
    message: bytes | str, encoding_aes_key: str, recipient_id: str
) -> str:
    """Convenience wrapper for one encrypted reply."""
    return WeChatCrypto(encoding_aes_key, recipient_id).encrypt(message)


def decrypt_message(
    ciphertext: str | bytes, encoding_aes_key: str, recipient_id: str
) -> bytes:
    """Convenience wrapper for one encrypted callback."""
    return WeChatCrypto(encoding_aes_key, recipient_id).decrypt(ciphertext)
