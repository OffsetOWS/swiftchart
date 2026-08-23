from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys

from dotenv import load_dotenv
import httpx


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

# Match the service's precedence: dedicated agent credentials first, then
# shared SwiftChart/OANDA configuration from the root file.
load_dotenv(ROOT / "trading_agent_bot" / ".env")
load_dotenv(ROOT / ".env")

from app.forex.oanda import OandaForexProvider  # noqa: E402
from app.trading_agent.config import TradingAgentSettings  # noqa: E402
from app.trading_agent.grok import GrokContextClient  # noqa: E402
from app.trading_agent.hermes import HermesOrchestrator  # noqa: E402


def _configured(name: str) -> bool:
    return bool(os.getenv(name, "").strip())


async def _telegram(token: str) -> None:
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(f"https://api.telegram.org/bot{token}/getMe")
        response.raise_for_status()
        payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError("Telegram returned ok=false")
    print(f"PASS Telegram bot: @{payload['result'].get('username', 'unknown')}")


async def _oanda() -> None:
    health = await OandaForexProvider().health()
    if not health.get("configured") or not health.get("connected"):
        raise RuntimeError(str(health.get("last_error") or "OANDA did not connect"))
    print(f"PASS OANDA: {health.get('environment')} account connected")


async def _bedrock(settings: TradingAgentSettings) -> None:
    import boto3

    def invoke() -> str:
        client = boto3.client("bedrock-runtime", region_name=settings.aws_region)
        response = client.converse(
            modelId=settings.bedrock_model_id,
            messages=[{"role": "user", "content": [{"text": "Reply exactly: Bedrock ready"}]}],
            inferenceConfig={"maxTokens": 16, "temperature": 0},
        )
        return str(response["output"]["message"]["content"][0]["text"])

    answer = await asyncio.to_thread(invoke)
    print(f"PASS Bedrock: {answer.strip()}")


async def _grok(settings: TradingAgentSettings) -> None:
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(
            f"{settings.xai_api_base_url}/models",
            headers={"Authorization": f"Bearer {settings.xai_api_key}"},
        )
        response.raise_for_status()
    context = await GrokContextClient(settings).fetch(
        "Latest EURUSD macro news and current market context"
    )
    if context is None:
        print("PASS Grok authentication; WARN current-context search unavailable (safe fallback)")
        return
    print("PASS Grok: Responses API with current-context search")


async def main() -> int:
    missing = []
    for name in (
        "TRADING_AGENT_TELEGRAM_BOT_TOKEN",
        "OANDA_API_KEY",
        "OANDA_ACCOUNT_ID",
        "XAI_API_KEY",
    ):
        if not _configured(name):
            missing.append(name)
    if not (_configured("TRADING_AGENT_ALLOWED_USER_IDS") or _configured("TRADING_AGENT_ALLOWED_CHAT_IDS")):
        missing.append("TRADING_AGENT_ALLOWED_USER_IDS or TRADING_AGENT_ALLOWED_CHAT_IDS")

    settings = TradingAgentSettings.from_env()
    orchestrator = HermesOrchestrator(settings)
    try:
        registered = orchestrator.register_tools()
        agent = orchestrator._agent_factory(
            **orchestrator._agent_kwargs(session_key="setup-check")
        )
        print(
            f"PASS Hermes {agent.provider}/{agent.api_mode}: "
            f"{len(registered)} read-only tools registered"
        )
    except Exception as exc:
        print(f"FAIL Hermes: {type(exc).__name__}: {exc}")
        return 1

    if missing:
        print("\nAdd these values to trading_agent_bot/.env:")
        for name in missing:
            print(f"- {name}")
        print("AWS credentials may come from environment variables or an attached IAM role.")
        return 2

    checks = (
        ("Telegram", _telegram(settings.telegram_bot_token)),
        ("OANDA", _oanda()),
        ("Bedrock", _bedrock(settings)),
        ("Grok", _grok(settings)),
    )
    failed = False
    for name, check in checks:
        try:
            await check
        except Exception as exc:
            failed = True
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
