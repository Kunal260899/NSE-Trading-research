from __future__ import annotations

from getpass import getpass
from pathlib import Path

from trading_assistant.providers.upstox.auth import save_access_token


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    env_path = project_root / ".env"
    token = getpass("Paste your Upstox Analytics Token (input hidden): ").strip()
    if not token:
        raise SystemExit("No token entered; .env was not changed.")
    save_access_token(env_path, token)
    print("UPSTOX_ACCESS_TOKEN saved to .env. Token value was not displayed.")


if __name__ == "__main__":
    main()
