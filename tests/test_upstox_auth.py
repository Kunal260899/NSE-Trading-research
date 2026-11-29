from urllib.parse import parse_qs, urlparse

import pytest

from trading_assistant.providers.upstox.auth import (
    UpstoxAuthenticationError,
    UpstoxOAuthClient,
    load_env_file,
    save_access_token,
)


def make_client():
    return UpstoxOAuthClient("client-id", "client-secret", "http://localhost/callback")


def test_login_url_contains_required_oauth_parameters():
    client = make_client()
    url, state = client.build_login_url(state="fixed-state")
    query = parse_qs(urlparse(url).query)

    assert url.startswith("https://api.upstox.com/v2/login/authorization/dialog?")
    assert query["client_id"] == ["client-id"]
    assert query["redirect_uri"] == ["http://localhost/callback"]
    assert query["response_type"] == ["code"]
    assert query["state"] == [state]


def test_extract_code_requires_and_validates_state():
    client = make_client()
    assert client.extract_code(
        "http://localhost/callback?code=abc123&state=valid", expected_state="valid"
    ) == "abc123"

    with pytest.raises(UpstoxAuthenticationError, match="state"):
        client.extract_code(
            "http://localhost/callback?code=abc123&state=wrong", expected_state="valid"
        )
    with pytest.raises(UpstoxAuthenticationError, match="full redirect URL"):
        client.extract_code("abc123", expected_state="valid")


def test_save_access_token_updates_env_file_without_duplicate_keys(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("UPSTOX_CLIENT_ID=my-id\nUPSTOX_ACCESS_TOKEN=old\n", encoding="utf-8")

    save_access_token(env_file, "new-token")
    contents = env_file.read_text(encoding="utf-8")
    assert contents.count("UPSTOX_ACCESS_TOKEN=") == 1
    assert "UPSTOX_ACCESS_TOKEN=new-token" in contents

    load_env_file(env_file)
    # Existing process values are intentionally never overwritten.


class FakeResponse:
    def __init__(self, payload, *, status_code=200, text=None):
        self.payload = payload
        self.status_code = status_code
        self.ok = 200 <= status_code < 400
        self.text = text if text is not None else str(payload)

    def json(self):
        return self.payload


def test_exchange_code_uses_documented_form_post(monkeypatch):
    from trading_assistant.providers.upstox import auth

    captured = {}

    def fake_post(url, *, headers, data, timeout):
        captured.update(url=url, headers=headers, data=data, timeout=timeout)
        return FakeResponse({"access_token": "test-access-token"})

    monkeypatch.setattr(auth.requests, "post", fake_post)
    result = make_client().exchange_code("single-use-code")

    assert result["access_token"] == "test-access-token"
    assert captured["url"] == auth.UPSTOX_TOKEN_URL
    assert captured["data"]["code"] == "single-use-code"
    assert captured["data"]["grant_type"] == "authorization_code"
    assert captured["headers"]["Content-Type"] == "application/x-www-form-urlencoded"
    assert captured["timeout"] == 20.0


def test_exchange_code_reports_cloudflare_block_without_exposing_credentials(monkeypatch):
    from trading_assistant.providers.upstox import auth

    def fake_post(*args, **kwargs):
        return FakeResponse(
            {},
            status_code=403,
            text='{"error_code":"browser_signature_banned","ray_id":"example"}',
        )

    monkeypatch.setattr(auth.requests, "post", fake_post)
    with pytest.raises(UpstoxAuthenticationError, match="HTTP 403") as exc_info:
        make_client().exchange_code("single-use-code")

    message = str(exc_info.value)
    assert "browser_signature_banned" in message
    assert "client-secret" not in message
