"""Sign-in helpers: link parsing, key format, signatures, token expiry."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
import json

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
import pytest

from .conftest import load_pure

api = load_pure("api")

STATE = "00000000-1111-4222-8333-444444444444"


@pytest.mark.parametrize(
    "text",
    [
        f"energysmart://auth/login/callback?state={STATE}",
        f"  'energysmart://auth/login/callback?state={STATE}&x=1'  ",
        f"Failed to launch auth/login/callback?state={STATE}",
        STATE,
        STATE.upper(),
    ],
)
def test_parse_state_accepts_link_or_bare_state(text: str) -> None:
    assert api.parse_state(text) == STATE


@pytest.mark.parametrize(
    "text",
    [
        "Failed to launch 'energysmart://auth/login/callback?state={s}' because the scheme "
        "does not have a registered handler.",
        "energysmart://auth/login/callback?state={s}.",
        "callback?foo=1&state={s}&bar=2",
        "'{s}'",
    ],
)
def test_parse_state_finds_the_state_in_a_pasted_console_line(text: str) -> None:
    assert api.parse_state(text.format(s=STATE)) == STATE


@pytest.mark.parametrize("text", ["", "energysmart://auth/login/callback", "state=abc", "hello"])
def test_parse_state_rejects_garbage(text: str) -> None:
    assert api.parse_state(text) is None


def test_public_key_is_base64_spki_of_a_p256_key() -> None:
    pem = api.generate_private_key()
    public = serialization.load_der_public_key(base64.b64decode(api.public_key_b64(pem)))
    assert isinstance(public, ec.EllipticCurvePublicKey)
    assert public.curve.name == "secp256r1"


def test_signature_verifies_against_the_public_key() -> None:
    pem = api.generate_private_key()
    challenge = api.challenge_now()
    signature = base64.b64decode(api.sign(pem, challenge))
    public = serialization.load_der_public_key(base64.b64decode(api.public_key_b64(pem)))
    public.verify(signature, challenge.encode(), ec.ECDSA(hashes.SHA256()))  # raises if bad


def test_challenge_is_utc_iso_with_z() -> None:
    challenge = api.challenge_now()
    assert challenge.endswith("Z")
    parsed = datetime.fromisoformat(challenge.replace("Z", "+00:00"))
    assert abs((datetime.now(UTC) - parsed).total_seconds()) < 5


def _jwt(claims: dict) -> str:
    def part(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


def test_token_expiry_reads_exp() -> None:
    assert api.token_expiry(_jwt({"exp": 1_800_000_000})) == datetime.fromtimestamp(
        1_800_000_000, UTC
    )


@pytest.mark.parametrize("token", [None, "", "opaque", _jwt({"iat": 1}), "a.!!!.c"])
def test_token_expiry_none_when_unknown(token: str | None) -> None:
    assert api.token_expiry(token) is None


class _Response:
    def __init__(self, status: int, text: str) -> None:
        self.status, self._text = status, text

    async def text(self) -> str:
        return self._text

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Session:
    """Answers every request with the same status and body."""

    def __init__(self, status: int, text: str = "{}") -> None:
        self._response = _Response(status, text)

    def request(self, *args: object, **kwargs: object) -> _Response:
        return self._response


async def _renew(status: int) -> None:
    client = api.EnergySmartApi(_Session(status))  # type: ignore[arg-type]
    await client.renew("refresh-token", api.generate_private_key())


@pytest.mark.parametrize("status", [400, 401, 403])
async def test_renewal_refused_means_sign_in_again(status: int) -> None:
    with pytest.raises(api.EnergySmartAuthError):
        await _renew(status)


@pytest.mark.parametrize("status", [408, 429, 500, 503])
async def test_renewal_passing_fault_keeps_the_sign_in(status: int) -> None:
    with pytest.raises(api.EnergySmartError) as raised:
        await _renew(status)
    assert not isinstance(raised.value, api.EnergySmartAuthError)


@pytest.mark.parametrize(
    ("status", "refused"), [(401, True), (403, True), (400, False), (404, False)]
)
async def test_data_read_only_401_403_count_as_refused(status: int, refused: bool) -> None:
    client = api.EnergySmartApi(_Session(status))  # type: ignore[arg-type]
    with pytest.raises(api.EnergySmartError) as raised:
        await client.get("access-token", "v2/objects/summary/123456")
    assert isinstance(raised.value, api.EnergySmartAuthError) is refused
