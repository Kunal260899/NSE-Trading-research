from __future__ import annotations

import os
import re
import secrets
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests

UPSTOX_LOGIN_URL = "https://api.upstox.com/v2/login/authorization/dialog"
UPSTOX_TOKEN_URL = "https://api.upstox.com/v2/login/authorization/token"


class UpstoxAuthenticationError(RuntimeError):
    """Raised for failed Upstox OAuth operations."""


def load_env_file(path: str | Path = ".env") -> None:
    """Load simple KEY=VALUE entries without overwriting existing environment."""
    env_path = Path(path)
    if not env_path.is_file():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key:
            os.environ.setdefault(key, value)


class UpstoxOAuthClient:
    """Minimal OAuth authorization-code client for a personal local app."""

    def __init__(self, client_id: str, client_secret: str, redirect_uri: str) -> None:
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.redirect_uri = redirect_uri.strip()
        if not self.client_id or not self.client_secret or not self.redirect_uri:
            raise ValueError(
                "UPSTOX_CLIENT_ID, UPSTOX_CLIENT_SECRET and "
                "UPSTOX_REDIRECT_URI must all be configured"
            )

    def build_login_url(self, state: str | None = None) -> tuple[str, str]:
        state = state or secrets.token_urlsafe(24)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "state": state,
            }
        )
        return f"{UPSTOX_LOGIN_URL}?{query}", state

    @staticmethod
    def extract_code(redirect_or_code: str, *, expected_state: str) -> str:
        """Extract the code from the full callback URL and verify OAuth state."""
        value = redirect_or_code.strip()
        parsed = urlparse(value)
        if not parsed.scheme or not parsed.netloc:
            raise UpstoxAuthenticationError(
                "Paste the full redirect URL from Upstox, not only the code, "
                "so the OAuth state can be verified."
            )

        query = parse_qs(parsed.query)
        code = (query.get("code") or [""])[0]
        state = (query.get("state") or [""])[0]
        error = (query.get("error") or [""])[0]
        if error:
            raise UpstoxAuthenticationError(f"Upstox authorization failed: {error}")
        if not code:
            raise UpstoxAuthenticationError("The redirect URL did not contain an auth code")
        if not secrets.compare_digest(state, expected_state):
            raise UpstoxAuthenticationError("OAuth state did not match; restart login")
        return code

    def exchange_code(self, code: str, *, timeout_seconds: float = 20.0) -> dict:
        if not code.strip():
            raise ValueError("authorization code cannot be empty")
        form = {
            "code": code.strip(),
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "redirect_uri": self.redirect_uri,
            "grant_type": "authorization_code",
        }
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        try:
            # Use requests, matching Upstox's published Python example for this endpoint.
            response = requests.post(
                UPSTOX_TOKEN_URL,
                headers=headers,
                data=form,
                timeout=timeout_seconds,
            )
        except requests.RequestException as exc:
            raise UpstoxAuthenticationError(
                f"Upstox token exchange request failed: {exc}"
            ) from exc

        if not response.ok:
            detail = response.text[:500]
            raise UpstoxAuthenticationError(
                f"Upstox token exchange failed (HTTP {response.status_code}): {detail}"
            )

        try:
            result = response.json()
        except requests.JSONDecodeError as exc:
            raise UpstoxAuthenticationError(
                "Upstox token exchange returned an invalid JSON response"
            ) from exc

        access_token = result.get("access_token") if isinstance(result, dict) else None
        if not access_token:
            raise UpstoxAuthenticationError(
                "Upstox returned a response without an access_token"
            )
        return result


def save_access_token(env_path: str | Path, access_token: str) -> None:
    """Write/update UPSTOX_ACCESS_TOKEN in the local, git-ignored .env file."""
    if not access_token.strip():
        raise ValueError("access_token cannot be empty")

    path = Path(env_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    replacement = f"UPSTOX_ACCESS_TOKEN={access_token.strip()}"
    pattern = re.compile(r"^\s*UPSTOX_ACCESS_TOKEN\s*=")
    replaced = False
    output: list[str] = []
    for line in lines:
        if pattern.match(line):
            if not replaced:
                output.append(replacement)
                replaced = True
        else:
            output.append(line)
    if not replaced:
        if output and output[-1].strip():
            output.append("")
        output.append(replacement)

    path.write_text("\n".join(output) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        # Windows does not support POSIX permission bits in the same way.
        pass
