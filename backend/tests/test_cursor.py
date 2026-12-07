"""app.cursor: signing, verification and secret validation (no HTTP)."""

import base64
import json

import pytest

from app.cursor import MIN_SECRET_LENGTH, Cursor, CursorCodec, CursorInvalid, signing_key

KEY = signing_key("k" * MIN_SECRET_LENGTH)
CURSOR = Cursor(sid="ab" * 16, mid="1082591", pos=7, mv="20261205-lr-3c091d5c8cc8", ds="sha256:" + "0" * 64,
                exp=2_000_000_000)


def test_round_trip_and_deterministic_encoding():
    codec = CursorCodec(KEY)
    token = codec.encode(CURSOR)
    assert token.startswith("v1.") and token.count(".") == 2
    assert codec.encode(CURSOR) == token                      # same fields, same string
    assert CursorCodec(KEY).decode(token) == CURSOR           # any instance with the key verifies it
    assert codec.decode(codec.encode(CURSOR.advanced())).pos == 8


def test_payload_is_readable_and_holds_only_the_session_fields():
    payload = CursorCodec(KEY).encode(CURSOR).split(".")[1]
    data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert set(data) == {"sid", "mid", "pos", "mv", "ds", "exp"}


def _reencode_payload(token: str, **changes) -> str:
    v, payload, sig = token.split(".")
    data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    data.update(changes)
    new = base64.urlsafe_b64encode(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).rstrip(b"=")
    return f"{v}.{new.decode()}.{sig}"


@pytest.mark.parametrize("mutate", [
    lambda t: _reencode_payload(t, pos=99),                                  # changed position, old signature
    lambda t: _reencode_payload(t, mid="1175358"),                           # changed match
    lambda t: t[:-2] + ("AA" if not t.endswith("AA") else "BB"),             # changed signature
    lambda t: "v2" + t[2:],                                                  # unknown version
    lambda t: t + ".x",                                                      # extra part
    lambda t: t.replace(".", "", 1),                                         # missing part
    lambda t: "v1.!!!.???",                                                  # not base64url
    lambda t: "",
    lambda t: "v1." + "A" * 2000 + ".A",                                     # absurdly long
])
def test_tampering_is_refused(mutate):
    codec = CursorCodec(KEY)
    with pytest.raises(CursorInvalid):
        codec.decode(mutate(codec.encode(CURSOR)))


def test_another_key_is_refused():
    token = CursorCodec(signing_key("o" * MIN_SECRET_LENGTH)).encode(CURSOR)
    with pytest.raises(CursorInvalid, match="signature"):
        CursorCodec(KEY).decode(token)


@pytest.mark.parametrize("secret", [None, "", "   ", "short", "x" * (MIN_SECRET_LENGTH - 1)])
def test_missing_or_short_secrets_are_refused(secret):
    with pytest.raises(ValueError, match="SIMULATION_SECRET"):
        signing_key(secret)


@pytest.mark.parametrize("token", ["v1.é.AAAA", "v1.ééé.QUFB", "v1.eyJ9☃.AAAA", "v1.A.é"])
def test_non_ascii_parts_are_invalid_not_a_crash(token):
    with pytest.raises(CursorInvalid):
        CursorCodec(KEY).decode(token)
