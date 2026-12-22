"""Client for the Ignitis EnergySmart service. No Home Assistant imports.

Sign-in: the user signs in at login.ignitis.lt (Smart-ID, Mobile-ID or a bank)
and the page hands back an ``energysmart://auth/login/callback?state=…`` link.
The state is exchanged, together with the public half of a P-256 key created
for this installation, for an access token (24 h) and a refresh token. Renewing
the access token needs the refresh token plus a timestamp signed with that key;
every renewal returns a new refresh token, which replaces the old one.
"""

from __future__ import annotations

import base64
from datetime import UTC, date, datetime
import json
import re
from typing import Any
import uuid

import aiohttp
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .const import API_BASE, DEFAULT_LOGIN_URL

USER_AGENT = "okhttp/4.12.0"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=60)


class EnergySmartError(Exception):
    """The service could not be reached or answered with something unexpected."""


class EnergySmartAuthError(EnergySmartError):
    """The service refused the sign-in link, the refresh token or the access token."""


# ---- keys and tokens -------------------------------------------------------


def generate_private_key() -> str:
    """Return a new P-256 private key as PKCS#8 PEM."""
    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def _load_key(private_key_pem: str) -> ec.EllipticCurvePrivateKey:
    key = serialization.load_pem_private_key(private_key_pem.encode(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise ValueError("not an EC private key")
    return key


def public_key_b64(private_key_pem: str) -> str:
    """Base64 of the X.509 SubjectPublicKeyInfo (DER) of the key."""
    der = (
        _load_key(private_key_pem)
        .public_key()
        .public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    return base64.b64encode(der).decode()


def sign(private_key_pem: str, text: str) -> str:
    """Base64 of the DER ECDSA (SHA-256) signature of the UTF-8 text."""
    signature = _load_key(private_key_pem).sign(text.encode(), ec.ECDSA(hashes.SHA256()))
    return base64.b64encode(signature).decode()


def challenge_now() -> str:
    """The current UTC time in ISO 8601 with a Z suffix (the renewal challenge)."""
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def token_expiry(token: str | None) -> datetime | None:
    """The ``exp`` of a JWT as an aware UTC datetime, or None when it has none."""
    if not token:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        exp = json.loads(base64.urlsafe_b64decode(payload))["exp"]
        return datetime.fromtimestamp(int(exp), UTC)
    except (ValueError, KeyError, TypeError):
        return None


_STATE_IN_LINK = re.compile(r"state=([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})")


def parse_state(text: str) -> str | None:
    """Pull the state out of a pasted callback link (or accept a bare state)."""
    text = (text or "").strip()
    # Anywhere in the text, so the browser's whole console line works too.
    match = _STATE_IN_LINK.search(text)
    if match:
        text = match.group(1)
    try:
        return str(uuid.UUID(text.strip("'\"`.,;<> ")))
    except ValueError:
        return None


# ---- HTTP ------------------------------------------------------------------


# A refused access token answers 401. The two sign-in calls also answer 400 for a
# state or refresh token the service does not accept. Anything else (408, 429,
# 5xx …) is a passing fault: the saved sign-in is kept and the call is retried.
_TOKEN_REFUSED = frozenset({401, 403})
_SIGN_IN_REFUSED = frozenset({400, 401, 403})


class EnergySmartApi:
    """Thin async client; the caller owns token storage."""

    def __init__(self, session: aiohttp.ClientSession, base_url: str = API_BASE) -> None:
        self._session = session
        self._base = base_url.rstrip("/")

    async def _request(
        self,
        method: str,
        path: str,
        *,
        access_token: str | None = None,
        form: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        refusal_statuses: frozenset[int] = _TOKEN_REFUSED,
    ) -> Any:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        try:
            async with self._session.request(
                method,
                f"{self._base}/{path}",
                data=form,
                params=params,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
            ) as resp:
                text = await resp.text()
                status = resp.status
        except (TimeoutError, aiohttp.ClientError) as err:
            raise EnergySmartError(f"{path}: {err!r}") from err
        if status in refusal_statuses:
            raise EnergySmartAuthError(f"{path}: HTTP {status}")
        if status >= 400:
            raise EnergySmartError(f"{path}: HTTP {status}")
        try:
            return json.loads(text)
        except ValueError as err:
            raise EnergySmartError(f"{path}: response is not JSON") from err

    @staticmethod
    def _tokens(body: Any, path: str) -> dict[str, Any]:
        if (
            isinstance(body, dict)
            and "accessToken" not in body
            and isinstance(body.get("data"), dict)
        ):
            body = body["data"]
        if (
            not isinstance(body, dict)
            or not body.get("accessToken")
            or not body.get("refreshToken")
        ):
            raise EnergySmartAuthError(f"{path}: no tokens in the response")
        return body

    async def login_url(self) -> str:
        """The sign-in page the app opens (published in the service's settings)."""
        try:
            body = await self._request("GET", "general/settings/android")
        except EnergySmartError:
            return DEFAULT_LOGIN_URL
        if isinstance(body, dict) and isinstance(body.get("data"), dict):
            body = body["data"]
        url = body.get("ignLoginUrl") if isinstance(body, dict) else None
        return url if isinstance(url, str) and url.startswith("https://") else DEFAULT_LOGIN_URL

    async def sign_in(self, state: str, private_key_pem: str) -> dict[str, Any]:
        """Exchange the state for tokens. Returns {accessToken, refreshToken, user}."""
        body = await self._request(
            "POST",
            "users/ign/token",
            form={"state": state, "publicKey": public_key_b64(private_key_pem)},
            refusal_statuses=_SIGN_IN_REFUSED,
        )
        return self._tokens(body, "users/ign/token")

    async def renew(self, refresh_token: str, private_key_pem: str) -> dict[str, Any]:
        """Get a new access token. The returned refresh token replaces the old one."""
        challenge = challenge_now()
        body = await self._request(
            "POST",
            "users/ign/refresh",
            form={
                "refreshToken": refresh_token,
                "challenge": challenge,
                "signature": sign(private_key_pem, challenge),
                "platform": "android",
            },
            refusal_statuses=_SIGN_IN_REFUSED,
        )
        return self._tokens(body, "users/ign/refresh")

    async def get(self, access_token: str, path: str) -> Any:
        """GET any read-only path (relative to the API base)."""
        return await self._request("GET", path, access_token=access_token)

    async def usage(
        self, access_token: str, object_id: str, first: date, last: date
    ) -> dict[str, Any]:
        """Hourly usage for first..last (inclusive) plus the stored-energy balance."""
        body = await self._request(
            "GET",
            f"v2/objects/usage/{object_id}/day",
            access_token=access_token,
            params={
                "dateFrom": first.isoformat(),
                "dateTo": last.isoformat(),
                "interval": "hour",
            },
        )
        if not isinstance(body, dict):
            raise EnergySmartError("usage: unexpected response")
        return body
