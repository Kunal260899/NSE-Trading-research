"""Fail fast on an expired/expiring Upstox token instead of discovering it mid-session."""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class TokenStatus:
    ok: bool
    expires_at: datetime | None
    seconds_left: float | None
    message: str


def check_token(token: str, *, now: datetime | None = None, min_seconds_left: float = 3600.0) -> TokenStatus:
    now = now or datetime.now(timezone.utc)
    if not token or not token.strip():
        return TokenStatus(False, None, None, "token missing")
    parts = token.strip().split(".")
    if len(parts) != 3:
        return TokenStatus(True, None, None, "token is not a JWT; expiry unknown (verify with a live API call)")
    try:
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        exp = claims.get("exp")
        if exp is None:
            return TokenStatus(True, None, None, "no exp claim; expiry unknown")
        expires = datetime.fromtimestamp(float(exp), tz=timezone.utc)
    except Exception:  # noqa: BLE001
        return TokenStatus(True, None, None, "could not decode token expiry")
    left = (expires - now).total_seconds()
    if left <= 0:
        return TokenStatus(False, expires, left, "token expired")
    if left < min_seconds_left:
        return TokenStatus(False, expires, left, f"token expires in {left / 60:.0f} min; refresh before the session")
    return TokenStatus(True, expires, left, "ok")
