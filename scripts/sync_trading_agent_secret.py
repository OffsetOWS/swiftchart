from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from dotenv import dotenv_values


SECRET_NAME = "swiftchart/trading-agent/runtime"
RUNTIME_KEYS = (
    "TRADING_AGENT_TELEGRAM_BOT_TOKEN",
    "TRADING_AGENT_ALLOWED_USER_IDS",
    "TRADING_AGENT_ALLOWED_CHAT_IDS",
    "OANDA_API_KEY",
    "OANDA_ACCOUNT_ID",
    "OANDA_ENV",
    "OANDA_BASE_URL",
    "XAI_API_KEY",
    "XAI_API_BASE_URL",
    "TRADING_AGENT_GROK_MODEL",
    "TRADING_AGENT_GROK_TIMEOUT_SECONDS",
    "CMC_API_KEY",
)
DEFAULTS = {
    "TRADING_AGENT_ALLOWED_USER_IDS": "",
    "TRADING_AGENT_ALLOWED_CHAT_IDS": "",
    "OANDA_ENV": "practice",
    "OANDA_BASE_URL": "https://api-fxpractice.oanda.com",
    "XAI_API_KEY": "",
    "XAI_API_BASE_URL": "https://api.x.ai/v1",
    "TRADING_AGENT_GROK_MODEL": "grok-4.6",
    "TRADING_AGENT_GROK_TIMEOUT_SECONDS": "50",
    "CMC_API_KEY": "",
}


def load_runtime_values(project_root: Path) -> dict[str, str]:
    values = {
        **dotenv_values(project_root / ".env"),
        **dotenv_values(project_root / "trading_agent_bot" / ".env"),
    }
    payload = {
        key: str(values.get(key) or DEFAULTS.get(key, "")).strip()
        for key in RUNTIME_KEYS
    }
    required = (
        "TRADING_AGENT_TELEGRAM_BOT_TOKEN",
        "OANDA_API_KEY",
        "OANDA_ACCOUNT_ID",
    )
    missing = [key for key in required if not payload[key]]
    if not payload["TRADING_AGENT_ALLOWED_USER_IDS"] and not payload[
        "TRADING_AGENT_ALLOWED_CHAT_IDS"
    ]:
        missing.append("TRADING_AGENT_ALLOWED_USER_IDS or TRADING_AGENT_ALLOWED_CHAT_IDS")
    if missing:
        raise RuntimeError(f"Missing required local environment values: {', '.join(missing)}")
    return payload


def sync_secret(*, profile: str, region: str, project_root: Path) -> str:
    payload = load_runtime_values(project_root)
    session = boto3.Session(profile_name=profile, region_name=region)
    client = session.client(
        "secretsmanager",
        config=Config(
            retries={"total_max_attempts": 5, "mode": "adaptive"},
            connect_timeout=5,
            read_timeout=15,
        ),
    )
    secret_string = json.dumps(payload, separators=(",", ":"))
    try:
        current = client.describe_secret(SecretId=SECRET_NAME)
    except client.exceptions.ResourceNotFoundException:
        response = client.create_secret(
            Name=SECRET_NAME,
            Description="Runtime credentials for the separate read-only SwiftChart Telegram agent",
            SecretString=secret_string,
            Tags=[
                {"Key": "Project", "Value": "SwiftChart"},
                {"Key": "Service", "Value": "TradingAgent"},
            ],
        )
        return str(response["ARN"])
    client.put_secret_value(SecretId=SECRET_NAME, SecretString=secret_string)
    return str(current["ARN"])


def main() -> int:
    parser = argparse.ArgumentParser(description="Synchronize ignored local agent env files to AWS.")
    parser.add_argument("--profile", default="swiftchart-agent")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    args = parser.parse_args()
    if args.region != "us-east-1":
        print("Error: this project is restricted to us-east-1", file=sys.stderr)
        return 2
    try:
        arn = sync_secret(
            profile=args.profile,
            region=args.region,
            project_root=args.project_root.resolve(),
        )
    except (ClientError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Synchronized {len(RUNTIME_KEYS)} runtime settings to {arn}")
    print("Secret values were not printed or written to the project.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
