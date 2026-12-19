"""Narrow native Apple code exchange and verification. No client-selected trust inputs."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.schemas.account import AppleExchange

_ISSUER = "https://appleid.apple.com"
_MAX_RESPONSE = 32768


class InvalidLogin(Exception):
    """An unverified login must never reach session issuance."""


class AppleUnavailable(Exception):
    """Unavailable or misconfigured provider."""


@dataclass(frozen=True)
class AppleClient:
    team: str
    audience: str
    secret: str = field(repr=False)

    @property
    def scope(self) -> str:
        return _digest(self.team, self.audience)


def configured_client() -> AppleClient:
    client = AppleClient(
        os.getenv("ACCOUNT_APPLE_TEAM_ID", ""),
        os.getenv("ACCOUNT_APPLE_CLIENT_ID", ""),
        os.getenv("ACCOUNT_APPLE_CLIENT_SECRET", ""),
    )
    if not all(value.strip() for value in (client.team, client.audience, client.secret)):
        raise AppleUnavailable
    return client


def _digest(namespace: str, value: str) -> str:
    return hashlib.sha256(json.dumps([namespace, value]).encode()).hexdigest()


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate property")
        result[key] = value
    return result


def _object(raw: bytes) -> dict[str, object]:
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(value, dict):
        raise ValueError("expected object")
    return value


def _decode(value: object) -> bytes:
    if not isinstance(value, str) or not re.fullmatch("[A-Za-z0-9_-]+", value):
        raise ValueError("invalid encoding")
    result = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if base64.urlsafe_b64encode(result).rstrip(b"=") != value.encode():
        raise ValueError("noncanonical encoding")
    return result


def _verify(token: object, keys: list[object], audience: str, nonce: str) -> str:
    if not isinstance(token, str) or len(token) > 8192:
        raise InvalidLogin
    header, payload, signature = token.split(".")
    metadata = _object(_decode(header))
    kid = metadata.get("kid")
    if (
        not isinstance(kid, str)
        or not kid
        or metadata.get("alg") != "RS256"
        or set(metadata) - {"alg", "kid", "typ"}
        or metadata.get("typ", "JWT") != "JWT"
    ):
        raise InvalidLogin
    candidates = [key for key in keys if isinstance(key, dict) and key.get("kid") == kid]
    if len(candidates) != 1:
        raise InvalidLogin
    key = candidates[0]
    if (key.get("kty"), key.get("use"), key.get("alg")) != ("RSA", "sig", "RS256"):
        raise InvalidLogin
    modulus = int.from_bytes(_decode(key.get("n")), "big")
    exponent = int.from_bytes(_decode(key.get("e")), "big")
    if not 2048 <= modulus.bit_length() <= 4096 or exponent != 65537:
        raise InvalidLogin
    rsa.RSAPublicNumbers(exponent, modulus).public_key().verify(
        _decode(signature),
        f"{header}.{payload}".encode("ascii"),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    claims = _object(_decode(payload))
    subject, issued, expiry = claims.get("sub"), claims.get("iat"), claims.get("exp")
    now = int(time.time())
    valid_from = claims.get("nbf", issued)
    if (
        claims.get("iss") != _ISSUER
        or claims.get("aud") != audience
        or claims.get("nonce") != nonce
        or not isinstance(subject, str)
        or not re.fullmatch(r"[!-~]{1,255}", subject)
        or type(issued) is not int
        or type(expiry) is not int
        or type(valid_from) is not int
        or not issued <= now < expiry
        or valid_from > now
    ):
        raise InvalidLogin
    return subject


async def _fetch(
    client: httpx.AsyncClient, path: str, data: dict[str, str] | None = None
) -> dict[str, object]:
    async with client.stream(
        "GET" if data is None else "POST", _ISSUER + path, data=data
    ) as response:
        if response.status_code == 400 and data is not None:
            raise InvalidLogin
        if (
            response.status_code != 200
            or response.headers.get("content-encoding", "identity") != "identity"
        ):
            raise AppleUnavailable
        raw = bytearray()
        async for chunk in response.aiter_bytes():
            if len(raw) + len(chunk) > _MAX_RESPONSE:
                raise AppleUnavailable
            raw.extend(chunk)
        return _object(bytes(raw))


async def verified_subject(client: AppleClient, attempt: AppleExchange, nonce: str) -> str:
    """Verify both ID tokens against the same, fresh Apple key set and challenge."""
    try:
        async with (
            asyncio.timeout(10),
            httpx.AsyncClient(
                timeout=4,
                trust_env=False,
                follow_redirects=False,
                headers={"Accept-Encoding": "identity"},
            ) as http,
        ):
            keys = (await _fetch(http, "/auth/keys")).get("keys")
            if not isinstance(keys, list):
                raise AppleUnavailable
            token = attempt.identity_token.get_secret_value()
            subject = _verify(token, keys, client.audience, nonce)
            exchange = await _fetch(
                http,
                "/auth/token",
                {
                    "client_id": client.audience,
                    "client_secret": client.secret,
                    "grant_type": "authorization_code",
                    "code": attempt.code.get_secret_value(),
                },
            )
            if _verify(exchange.get("id_token"), keys, client.audience, nonce) != subject:
                raise InvalidLogin
            return _digest(client.team, subject)
    except (ValueError, RecursionError, InvalidSignature) as exc:
        raise InvalidLogin from exc
    except (httpx.HTTPError, TimeoutError) as exc:
        raise AppleUnavailable from exc
