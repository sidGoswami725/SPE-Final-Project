"""Signed, stateless session cursors for Simulated Live.

A cursor is everything the server needs to continue a simulation, signed so that a client cannot change it:

    v1.<payload>.<signature>

- `payload`: base64url (no padding) of compact JSON with sorted keys:
  `{"ds": dataset checksum, "exp": expiry (Unix seconds), "mid": match id, "mv": model version,
    "pos": revealed position, "sid": session id}`.
- `signature`: base64url of HMAC-SHA256(key, "v1." + payload), compared in constant time.

The payload is readable by the client and holds nothing about the future of the match. Cursors are
deterministic: the same fields always give the same string, so retrying a request gives the same response.
The expiry is fixed when the session starts and copied into every later cursor.

The key comes from `SIMULATION_SECRET`. Every replica must share it; the server keeps no session state.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from dataclasses import asdict, dataclass

VERSION = "v1"
MIN_SECRET_LENGTH = 32
MAX_CURSOR_LENGTH = 1024        # a real cursor is about 300 characters; anything far longer is refused unread
_FIELDS = {"sid": str, "mid": str, "pos": int, "mv": str, "ds": str, "exp": int}


class CursorInvalid(ValueError):
    """Malformed, tampered with, or signed with another key: HTTP 400."""


@dataclass(frozen=True)
class Cursor:
    sid: str      # session id
    mid: str      # match id
    pos: int      # entries revealed so far (0 = nothing revealed)
    mv: str       # model version the session started with
    ds: str       # dataset checksum the session started with
    exp: int      # expiry, Unix seconds

    def advanced(self) -> Cursor:
        return Cursor(self.sid, self.mid, self.pos + 1, self.mv, self.ds, self.exp)


def signing_key(secret: str | None) -> bytes:
    """The HMAC key from SIMULATION_SECRET. Raises ValueError if it is missing or too short."""
    if secret is None or not secret.strip():
        raise ValueError("SIMULATION_SECRET is not set")
    if len(secret) < MIN_SECRET_LENGTH:
        raise ValueError(f"SIMULATION_SECRET must be at least {MIN_SECRET_LENGTH} characters")
    return secret.encode("utf-8")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    if not text or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for c in text):
        raise CursorInvalid("cursor is not valid base64url")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as exc:
        raise CursorInvalid("cursor is not valid base64url") from exc


class CursorCodec:
    def __init__(self, key: bytes) -> None:
        self._key = key

    def _sign(self, signed: bytes) -> bytes:
        return hmac.new(self._key, signed, hashlib.sha256).digest()

    def encode(self, cursor: Cursor) -> str:
        payload = _b64(json.dumps(asdict(cursor), sort_keys=True, separators=(",", ":")).encode("utf-8"))
        signed = f"{VERSION}.{payload}"
        return f"{signed}.{_b64(self._sign(signed.encode('ascii')))}"

    def decode(self, token: str) -> Cursor:
        """The verified cursor. Raises CursorInvalid; expiry and version checks are the caller's."""
        if not isinstance(token, str) or len(token) > MAX_CURSOR_LENGTH:
            raise CursorInvalid("invalid cursor")
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != VERSION:
            raise CursorInvalid("invalid cursor format")
        payload = _unb64(parts[1])    # checks the characters first, so the HMAC input below is always ASCII
        signature = _unb64(parts[2])
        if not hmac.compare_digest(signature, self._sign(f"{parts[0]}.{parts[1]}".encode("ascii"))):
            raise CursorInvalid("invalid cursor signature")
        try:
            data = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:   # unreachable unless the key leaked
            raise CursorInvalid("invalid cursor payload") from exc
        if not isinstance(data, dict) or set(data) != set(_FIELDS):
            raise CursorInvalid("invalid cursor payload")
        for name, kind in _FIELDS.items():
            if type(data[name]) is not kind:
                raise CursorInvalid("invalid cursor payload")
        if data["pos"] < 0:
            raise CursorInvalid("invalid cursor payload")
        return Cursor(**data)
