from __future__ import annotations

import argparse
import os
from pathlib import Path

from trading_assistant.providers.upstox.auth import (
    UpstoxOAuthClient,
    load_env_file,
    save_access_token,
)


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    env_path = project_root / ".env"
    load_env_file(env_path)

    parser = argparse.ArgumentParser(
        description="Complete Upstox OAuth login and save the market-data access token."
    )
    parser.add_argument(
        "--env-file", type=Path, default=env_path,
        help="Local environment file to read/update (default: .env)",
    )
    args = parser.parse_args()
    if args.env_file != env_path:
        load_env_file(args.env_file)

    client = UpstoxOAuthClient(
        os.getenv("UPSTOX_CLIENT_ID", ""),
        os.getenv("UPSTOX_CLIENT_SECRET", ""),
        os.getenv("UPSTOX_REDIRECT_URI", ""),
    )
    login_url, state = client.build_login_url()

    print("Open this URL in your browser and sign in to Upstox:\n")
    print(login_url)
    print("\nAfter approval, paste the FULL redirected URL below.")
    print("The authorization code is single-use and should not be shared.\n")
    callback_url = input("Redirect URL: ").strip()
    code = client.extract_code(callback_url, expected_state=state)
    token_response = client.exchange_code(code)
    save_access_token(args.env_file, token_response["access_token"])
    print(f"Access token saved to {args.env_file}. Token value was not displayed.")
    expires_at = token_response.get("expires_at")
    if expires_at:
        print(f"Token expiry reported by Upstox: {expires_at}")


if __name__ == "__main__":
    main()
