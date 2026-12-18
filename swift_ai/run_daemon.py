"""Continuous Phase 4C runtime daemon connecting SwiftChart signals, 4h candles, Gemini, execution_bot, and Discord.

Strictly separates service credentials (`.env.service`: Discord + Gemini + read-only SwiftChart token)
from execution credentials (`.env.execution`: Hyperliquid Testnet signing key).
Trading stays disabled / paper mode by default.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
import logging
import os
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

from execution_bot.config import get_execution_settings
import execution_bot.storage as exec_storage
from execution_bot.testnet_guard import HYPERLIQUID_TESTNET_URL, validate_testnet_endpoint
from swift_ai.config import SwiftAISettings
from swift_ai.discord_bot.bot import create_discord_bot
from swift_ai.discord_bot.channel_setup import ensure_private_channels
from swift_ai.discord_bot.embeds import build_risk_alert_embed
from swift_ai.discord_bot.publisher import DiscordPublisher
from swift_ai.providers import build_provider
from swift_ai.runtime.config import DiscordChannelsConfig, Phase4BSettings
from swift_ai.runtime.orchestrator import AutonomousAgentOrchestrator
from swift_ai.runtime.state_store import RuntimeStateStore
from swift_ai.schemas import SignalInput
from swift_ai.service import SwiftAIDecisionService
from swift_ai.setup_credentials import FORBIDDEN_IN_SERVICE, parse_env_file
from swift_ai.storage import DecisionStore

logger = logging.getLogger("swift_ai.daemon")


def _parse_bool(val: str | None, default: bool = False) -> bool:
    if val is None or val == "":
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(val: str | None) -> int | None:
    if not val or not val.strip():
        return None
    return int(val.strip())


def load_separated_configs(
    *,
    service_env_path: Path,
    execution_env_path: Path,
    paper_24h: bool = False,
) -> tuple[SwiftAISettings, Phase4BSettings, dict[str, str]]:
    """Load service and execution configs strictly separated (LLM never receives signing keys)."""
    svc = parse_env_file(service_env_path)
    exe = parse_env_file(execution_env_path)

    leaked = FORBIDDEN_IN_SERVICE.intersection(svc.keys())
    if leaked:
        raise RuntimeError(f"Security violation: execution key(s) {sorted(leaked)} found in {service_env_path}.")

    def _svc(k: str, default: str = "") -> str:
        return svc.get(k, os.getenv(k, default)).strip()

    def _exe(k: str, default: str = "") -> str:
        return exe.get(k, default).strip()

    prefix = "swift_ai_paper24h" if paper_24h else "swift_ai_testnet"
    base_dir = service_env_path.parent

    ai_settings = SwiftAISettings(
        swift_ai_enabled=_parse_bool(_svc("SWIFT_AI_ENABLED", "true"), True),
        swift_ai_provider=_svc("SWIFT_AI_PROVIDER", "mock") or "mock",  # type: ignore[arg-type]
        swift_ai_gemini_model=_svc("SWIFT_AI_GEMINI_MODEL", "gemini-3.5-flash-lite"),
        swift_ai_gemini_allow_paid=False,
        swift_ai_openrouter_model=_svc("SWIFT_AI_OPENROUTER_MODEL", "openrouter/free"),
        swift_ai_openrouter_allow_paid=False,
        swift_ai_db_path=str(base_dir / f"{prefix}_decisions.db"),
        historical_intelligence_store_path=_svc("HISTORICAL_INTELLIGENCE_STORE_PATH", ""),
        gemini_api_key=SecretStr(_svc("GEMINI_API_KEY", "")),
        openrouter_api_key=SecretStr(_svc("OPENROUTER_API_KEY", "")),
    )

    # Paper-24h validation unconditionally forces paper mode & disabled live confirmation
    exec_mode = "paper" if paper_24h else ("live" if _exe("EXECUTION_MODE", "paper").lower() == "live" else "paper")
    live_confirm = False if paper_24h else _parse_bool(_exe("EXECUTION_LIVE_CONFIRM", "false"), False)
    auto_enabled = True if paper_24h else _parse_bool(_exe("SWIFT_AI_AUTONOMOUS_ENABLED", "false"), False)
    hl_url = validate_testnet_endpoint(
        _exe("EXECUTION_NETWORK", "testnet") or "testnet",
        _exe("EXECUTION_HYPERLIQUID_BASE_URL", HYPERLIQUID_TESTNET_URL) or HYPERLIQUID_TESTNET_URL,
    )

    p4b_settings = Phase4BSettings(
        autonomous_enabled=auto_enabled,
        execution_network="testnet",
        execution_hyperliquid_base_url=hl_url,
        execution_mode=exec_mode,  # type: ignore[arg-type]
        execution_live_confirm=live_confirm,
        runtime_db_path=str(base_dir / f"{prefix}_runtime.db"),
        decisions_db_path=ai_settings.swift_ai_db_path,
        execution_db_path=str(base_dir / f"{prefix}_execution_testnet.db"),
        historical_intelligence_store_path=ai_settings.historical_intelligence_store_path,
        starting_balance_usd=float(_exe("SWIFT_AI_STARTING_BALANCE_USD", "9000.0") or "9000.0"),
        max_risk_per_trade_percent=min(0.5, float(_exe("SWIFT_AI_MAX_RISK_PER_TRADE_PERCENT", "0.5") or "0.5")),
        max_combined_open_risk_percent=min(3.0, float(_exe("SWIFT_AI_MAX_COMBINED_OPEN_RISK_PERCENT", "3.0") or "3.0")),
        max_daily_loss_percent=min(3.0, float(_exe("SWIFT_AI_MAX_DAILY_LOSS_PERCENT", "3.0") or "3.0")),
        max_weekly_loss_percent=min(7.0, float(_exe("SWIFT_AI_MAX_WEEKLY_LOSS_PERCENT", "7.0") or "7.0")),
        max_drawdown_percent=min(15.0, float(_exe("SWIFT_AI_MAX_DRAWDOWN_PERCENT", "15.0") or "15.0")),
        max_leverage=min(3.0, float(_exe("SWIFT_AI_MAX_LEVERAGE", "3.0") or "3.0")),
        testnet_wallet_address=_exe("HL_TESTNET_WALLET_ADDRESS", ""),
        testnet_api_private_key=SecretStr(_exe("HL_TESTNET_API_PRIVATE_KEY", "")),
        discord_enabled=_parse_bool(_svc("DISCORD_ENABLED", "false"), False),
        discord_bot_token=SecretStr(_svc("DISCORD_BOT_TOKEN", "")),
        discord_guild_id=_parse_int(_svc("DISCORD_GUILD_ID", "")),
        discord_owner_user_id=_parse_int(_svc("DISCORD_OWNER_USER_ID", "")),
        channels=DiscordChannelsConfig(
            agent_status=_parse_int(_svc("DISCORD_CHANNEL_AGENT_STATUS", "")),
            incoming_signals=_parse_int(_svc("DISCORD_CHANNEL_INCOMING_SIGNALS", "")),
            ai_decisions=_parse_int(_svc("DISCORD_CHANNEL_AI_DECISIONS", "")),
            trade_execution=_parse_int(_svc("DISCORD_CHANNEL_TRADE_EXECUTION", "")),
            open_positions=_parse_int(_svc("DISCORD_CHANNEL_OPEN_POSITIONS", "")),
            closed_trades=_parse_int(_svc("DISCORD_CHANNEL_CLOSED_TRADES", "")),
            rejected_trades=_parse_int(_svc("DISCORD_CHANNEL_REJECTED_TRADES", "")),
            portfolio=_parse_int(_svc("DISCORD_CHANNEL_PORTFOLIO", "")),
            performance=_parse_int(_svc("DISCORD_CHANNEL_PERFORMANCE", "")),
            risk_alerts=_parse_int(_svc("DISCORD_CHANNEL_RISK_ALERTS", "")),
            ask_swift=_parse_int(_svc("DISCORD_CHANNEL_ASK_SWIFT", "")),
        ),
    )

    feed_cfg = {
        "api_base_url": _svc("SWIFTCHART_API_BASE_URL", "http://127.0.0.1:8000"),
        "api_token": _svc("AGENT_INTERNAL_API_TOKEN", ""),
        "readonly_db_path": _svc("SWIFTCHART_READONLY_DB_PATH", ""),
        # Public read-only market candles use mainnet info (full symbol coverage); execution remains strictly testnet-only
        "hl_info_url": _svc("SWIFTCHART_MARKET_INFO_URL", "https://api.hyperliquid.xyz"),
    }
    if paper_24h:
        # Paper-24h mode NEVER loads or retains any Hyperliquid signing key
        p4b_settings = p4b_settings.model_copy(
            update={"testnet_api_private_key": SecretStr(""), "execution_mode": "paper", "execution_live_confirm": False}
        )
    return ai_settings, p4b_settings, feed_cfg


def configure_isolated_execution_env(p4b: Phase4BSettings) -> None:
    """Apply Phase 4B isolated testnet execution settings to execution_bot without touching production DB."""
    os.environ["EXPERIMENTAL_PORTFOLIOS_ENABLED"] = "true"
    os.environ["EXPERIMENTAL_DATABASE_URL"] = f"sqlite:///{p4b.execution_db_path}"
    os.environ["EXECUTION_NETWORK"] = "testnet"
    os.environ["EXECUTION_HYPERLIQUID_BASE_URL"] = p4b.execution_hyperliquid_base_url
    os.environ["EXECUTION_EXCHANGE"] = "mock" if p4b.execution_mode == "paper" else "hyperliquid"
    os.environ["EXECUTION_MODE"] = p4b.execution_mode
    os.environ["EXECUTION_LIVE_CONFIRM"] = "true" if p4b.execution_live_confirm else "false"
    os.environ["STARTING_BALANCE"] = str(p4b.starting_balance_usd)
    os.environ["BASE_RISK_PERCENT"] = str(p4b.max_risk_per_trade_percent)
    os.environ["MAX_RISK_PERCENT"] = str(p4b.max_risk_per_trade_percent)
    os.environ["MAX_RISK_PER_TRADE_PERCENT"] = str(p4b.max_risk_per_trade_percent)
    os.environ["MAX_COMBINED_OPEN_RISK_PERCENT"] = str(p4b.max_combined_open_risk_percent)
    os.environ["MAX_DAILY_LOSS_PERCENT"] = str(p4b.max_daily_loss_percent)
    os.environ["MAX_WEEKLY_LOSS_PERCENT"] = str(p4b.max_weekly_loss_percent)
    os.environ["MAX_DRAWDOWN_PERCENT"] = str(p4b.max_drawdown_percent)
    os.environ["MAX_LEVERAGE"] = str(p4b.max_leverage)
    if p4b.testnet_wallet_address:
        os.environ["TESTNET_PORTFOLIO_D_ACCOUNT_ADDRESS"] = p4b.testnet_wallet_address
    key = p4b.testnet_api_private_key.get_secret_value().strip()
    if key:
        os.environ["TESTNET_PORTFOLIO_D_PRIVATE_KEY"] = key
    get_execution_settings.cache_clear()
    exec_storage._INITIALIZED = False
    exec_storage.init_db()


class SwiftChartSignalFeed:
    """Read-only feed for genuine SwiftChart signals and closed 4h Hyperliquid candles with disconnect recovery."""

    def __init__(
        self,
        *,
        api_base_url: str,
        api_token: str,
        hl_info_url: str = HYPERLIQUID_TESTNET_URL,
        readonly_db_path: str = "",
        lookback_hours: int = 8,
        min_created_at_utc: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_base_url = api_base_url.rstrip("/")
        self.api_token = api_token
        self.hl_info_url = hl_info_url.rstrip("/")
        self.readonly_db_path = readonly_db_path.strip()
        self.lookback_hours = int(lookback_hours)
        # Fresh-signal cutoff: when live testnet activates, never retroactively ingest older/paper signals
        self.min_created_at_utc = min_created_at_utc
        self._http_client = http_client

    async def _get_json(self, url: str, *, headers: dict[str, str] | None = None, params: dict[str, Any] | None = None) -> Any:
        if self._http_client is not None:
            r = await self._http_client.get(url, headers=headers, params=params)
            r.raise_for_status()
            return r.json()
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.get(url, headers=headers, params=params)
            r.raise_for_status()
            return r.json()

    async def _post_json(self, url: str, payload: dict[str, Any]) -> Any:
        if self._http_client is not None:
            r = await self._http_client.post(url, json=payload)
            r.raise_for_status()
            return r.json()
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(url, json=payload)
            r.raise_for_status()
            return r.json()

    async def fetch_ready_signals(self, timeframe: str = "4h") -> list[SignalInput]:
        """Fetch latest READY/TRADE SwiftChart signals (read-only SQLite URI or loopback HTTP)."""
        if self.readonly_db_path and Path(self.readonly_db_path).is_file():
            return await asyncio.to_thread(self._fetch_from_readonly_db, timeframe)
        headers = {"x-agent-token": self.api_token} if self.api_token else {}
        data = await self._get_json(
            f"{self.api_base_url}/internal/agent/scan",
            headers=headers,
            params={"market_type": "crypto", "timeframe": timeframe},
        )
        ideas = data.get("ideas") or data.get("signals") or (data if isinstance(data, list) else [])
        return self._parse_ideas(ideas, timeframe)

    def _fetch_from_readonly_db(self, timeframe: str) -> list[SignalInput]:
        import sqlite3

        cutoff_dt = datetime.now(UTC) - timedelta(hours=self.lookback_hours)
        if self.min_created_at_utc:
            min_dt = datetime.fromisoformat(self.min_created_at_utc.replace("Z", "+00:00"))
            if min_dt > cutoff_dt:
                cutoff_dt = min_dt
        cutoff_str = cutoff_dt.strftime("%Y-%m-%d %H:%M:%S")
        con = sqlite3.connect(f"file:{self.readonly_db_path}?mode=ro", uri=True, timeout=5.0)
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute(
                """
                SELECT id, symbol, timeframe, exchange, direction, market_regime, setup_score, confidence,
                       entry_zone_low, entry_zone_high, stop_loss, take_profit_1, take_profit_2,
                       reason, created_at, entry_status, setup_family, opportunity_key, strategy_version, strategy_decision
                FROM trade_ideas
                WHERE COALESCE(entry_status, 'READY') = 'READY'
                  AND COALESCE(strategy_decision, 'TRADE') = 'TRADE'
                  AND LOWER(timeframe) = ?
                  AND LOWER(COALESCE(exchange, 'hyperliquid')) = 'hyperliquid'
                  AND created_at >= ?
                ORDER BY id ASC
                LIMIT 50
                """,
                (timeframe.lower(), cutoff_str),
            ).fetchall()
        finally:
            con.close()
        return self._parse_ideas([dict(r) for r in rows], timeframe)

    def _parse_ideas(self, ideas: list[Any], timeframe: str) -> list[SignalInput]:
        out: list[SignalInput] = []
        for item in ideas:
            if not isinstance(item, dict):
                continue
            if str(item.get("entry_status") or "").upper() != "READY":
                continue
            decision = str(item.get("strategy_decision") or "TRADE").upper()
            if decision != "TRADE":
                continue
            ez = item.get("entry_zone") or []
            lo = float(item.get("entry_zone_low") or (ez[0] if len(ez) == 2 else 0))
            hi = float(item.get("entry_zone_high") or (ez[1] if len(ez) == 2 else 0))
            sl = float(item.get("stop_loss") or 0)
            tp1 = float(item.get("take_profit_1") or 0)
            tp2 = float(item.get("take_profit_2") or tp1)
            if not all(v > 0 for v in (lo, hi, sl, tp1, tp2)):
                continue
            sym = str(item.get("symbol") or "").upper()
            direction = str(item.get("direction") or "").upper()
            if direction not in {"LONG", "SHORT"}:
                continue
            dec_at = str(item.get("decision_at") or item.get("created_at") or datetime.now(UTC).isoformat())
            if " " in dec_at and "T" not in dec_at:
                dec_at = dec_at.replace(" ", "T", 1) + "+00:00"
            opp_key = str(item.get("opportunity_key") or f"hyperliquid:{sym}:{timeframe}:{direction}:{dec_at[:13]}")
            sig_id = str(item.get("signal_id") or opp_key)
            out.append(
                SignalInput(
                    signal_id=sig_id,
                    opportunity_key=opp_key,
                    symbol=sym,
                    timeframe=timeframe,
                    exchange=str(item.get("exchange") or "hyperliquid"),
                    direction=direction,  # type: ignore[arg-type]
                    setup_family=item.get("setup_family"),
                    market_regime=item.get("market_regime"),
                    strategy_version=str(item.get("strategy_version") or "v1"),
                    confidence_score=float(item.get("confidence_score") or item.get("confidence") or item.get("setup_score") or 75.0),
                    entry_status="READY",
                    strategy_decision="TRADE",
                    entry_zone_low=lo,
                    entry_zone_high=hi,
                    stop_loss=sl,
                    take_profit_1=tp1,
                    take_profit_2=tp2,
                    decision_at=dec_at,
                    reason=str(item.get("reason") or "")[:1000],
                )
            )
        return out

    async def fetch_closed_4h_candles(self, symbol: str, *, limit: int = 35) -> list[dict[str, Any]]:
        """Fetch strictly closed 4h candles from Hyperliquid `/info` (`candleSnapshot`)."""
        coin = symbol.upper().replace("USDT", "")
        now = datetime.now(UTC)
        end_ms = int(now.timestamp() * 1000)
        start_ms = int((now - timedelta(hours=4 * (limit + 2))).timestamp() * 1000)
        rows = await self._post_json(
            f"{self.hl_info_url}/info",
            {"type": "candleSnapshot", "req": {"coin": coin, "interval": "4h", "startTime": start_ms, "endTime": end_ms}},
        )
        candles: list[dict[str, Any]] = []
        for row in rows if isinstance(rows, list) else []:
            open_dt = datetime.fromtimestamp(int(row["t"]) / 1000.0, tz=UTC)
            if open_dt + timedelta(hours=4) > now:
                continue  # strictly closed bars only
            candles.append(
                {
                    "open_dt": open_dt,
                    "open": float(row["o"]),
                    "high": float(row["h"]),
                    "low": float(row["l"]),
                    "close": float(row["c"]),
                }
            )
        candles.sort(key=lambda c: c["open_dt"])
        return candles

    async def fetch_btc_returns(self) -> tuple[float | None, float | None]:
        """Return strictly closed-bar (btc_5d_return, btc_24h_return)."""
        bars = await self.fetch_closed_4h_candles("BTCUSDT", limit=35)
        r24 = (bars[-1]["close"] / bars[-7]["close"] - 1.0) if len(bars) >= 7 and bars[-7]["close"] > 0 else None
        r5d = (bars[-1]["close"] / bars[-31]["close"] - 1.0) if len(bars) >= 31 and bars[-31]["close"] > 0 else None
        return r5d, r24


async def run_daemon_cycle(
    orchestrator: AutonomousAgentOrchestrator,
    feed: SwiftChartSignalFeed,
) -> dict[str, Any]:
    """Execute one fault-tolerant daemon cycle (signals, C2 bar-0 resolution, virtual bars, reconciliation)."""
    summary: dict[str, Any] = {"ingested": 0, "duplicates": 0, "c2_resolved": 0, "virtual_closed": 0, "errors": []}

    # 1. Fetch BTC closed-bar context + genuine READY signals (disconnect-tolerant)
    btc_5d, btc_24h = None, None
    try:
        btc_5d, btc_24h = await feed.fetch_btc_returns()
    except Exception as exc:
        summary["errors"].append(f"btc_fetch:{type(exc).__name__}")

    try:
        signals = await feed.fetch_ready_signals(timeframe="4h")
        for sig in signals:
            enriched = sig.model_copy(
                update={
                    "btc_5d_return": sig.btc_5d_return if sig.btc_5d_return is not None else btc_5d,
                    "btc_24h_return": sig.btc_24h_return if sig.btc_24h_return is not None else btc_24h,
                }
            )
            res = await orchestrator.on_incoming_signal(enriched)
            if res["status"] == "duplicate_skipped":
                summary["duplicates"] += 1
            else:
                summary["ingested"] += 1
    except Exception as exc:
        summary["errors"].append(f"signal_poll:{type(exc).__name__}")

    # 2. Resolve pending C2 entries whose bar-0 has closed and bar-1 has opened
    for pending in orchestrator.state_store.list_pending_c2():
        try:
            bars = await feed.fetch_closed_4h_candles(pending["symbol"], limit=6)
            created_dt = datetime.fromisoformat(str(pending["created_at"]).replace("Z", "+00:00"))
            fwd = [b for b in bars if b["open_dt"] >= created_dt]
            if len(fwd) >= 2:
                bar0, bar1 = fwd[0], fwd[1]
                await orchestrator.on_c2_bar0_closed(
                    pending["signal_id"],
                    bar0_high=bar0["high"],
                    bar0_low=bar0["low"],
                    bar1_open=bar1["open"],
                )
                summary["c2_resolved"] += 1
        except Exception as exc:
            summary["errors"].append(f"c2_{pending['symbol']}:{type(exc).__name__}")

    # 3. Resolve open virtual trades on latest closed 4h bar
    open_syms = sorted({t["symbol"] for t in orchestrator.state_store.list_virtual_trades(status="open")})
    for sym in open_syms:
        try:
            bars = await feed.fetch_closed_4h_candles(sym, limit=2)
            if bars:
                latest = bars[-1]
                closed = await orchestrator.on_closed_bar(sym, bar_high=latest["high"], bar_low=latest["low"])
                summary["virtual_closed"] += len(closed)
        except Exception as exc:
            summary["errors"].append(f"virtual_{sym}:{type(exc).__name__}")

    return summary


async def run_service(
    *,
    service_env_path: Path,
    execution_env_path: Path,
    mode: str = "paper-24h",
    setup_channels: bool = False,
    poll_interval_seconds: int = 120,
    max_hours: float | None = None,
) -> None:
    paper_24h = mode == "paper-24h"
    ai_settings, p4b_settings, feed_cfg = load_separated_configs(
        service_env_path=service_env_path,
        execution_env_path=execution_env_path,
        paper_24h=paper_24h,
    )
    configure_isolated_execution_env(p4b_settings)

    decision_service = SwiftAIDecisionService(
        ai_settings,
        provider=build_provider(ai_settings),
        store=DecisionStore(ai_settings.swift_ai_db_path),
    )
    state_store = RuntimeStateStore(p4b_settings.runtime_db_path)

    if setup_channels:
        token = p4b_settings.discord_bot_token.get_secret_value().strip()
        if not token or not p4b_settings.discord_guild_id:
            raise RuntimeError("DISCORD_BOT_TOKEN and DISCORD_GUILD_ID must be set in .env.service for --setup-channels.")
        import discord

        client = discord.Client(intents=discord.Intents.default())

        @client.event
        async def on_ready():
            try:
                guild = client.get_guild(int(p4b_settings.discord_guild_id)) or await client.fetch_guild(int(p4b_settings.discord_guild_id))
                result = await ensure_private_channels(guild, setup_mode=True, persist_env_path=service_env_path)
                logger.info("Discord channel setup complete: created=%s reused=%s", result["created"], result["reused"])
            finally:
                await client.close()

        await client.start(token)
        return

    discord_client = None
    discord_task = None
    publisher = DiscordPublisher(p4b_settings, state_store)
    orchestrator = AutonomousAgentOrchestrator(
        p4b_settings,
        decision_service=decision_service,
        state_store=state_store,
        publisher=publisher,
    )

    if p4b_settings.discord_enabled and p4b_settings.discord_bot_token.get_secret_value().strip():
        discord_client, _tree, _ctrl = create_discord_bot(p4b_settings, orchestrator)
        publisher.client = discord_client
        discord_task = asyncio.create_task(discord_client.start(p4b_settings.discord_bot_token.get_secret_value().strip()))
        try:
            await asyncio.wait_for(discord_client.wait_until_ready(), timeout=15.0)
        except Exception as exc:
            logger.warning("Discord did not become ready within 15s (continuing fault-isolated): %s", type(exc).__name__)

    # Fresh-signal cutoff: live testnet daemon only processes signals created AFTER activation
    activation_cutoff = None if paper_24h else datetime.now(UTC).isoformat()
    feed = SwiftChartSignalFeed(
        api_base_url=feed_cfg["api_base_url"],
        api_token=feed_cfg["api_token"],
        hl_info_url=feed_cfg["hl_info_url"],
        readonly_db_path=feed_cfg["readonly_db_path"],
        min_created_at_utc=activation_cutoff,
    )

    await orchestrator.recover_on_restart()

    report_dir = service_env_path.parent / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_json_path = report_dir / "paper24h_validation_report.json"

    run_state = None
    deadline = None
    if paper_24h:
        run_state = state_store.get_or_init_paper24h_run(
            duration_hours=float(max_hours or 24.0),
            report_path=str(report_json_path),
        )
        deadline = datetime.fromisoformat(run_state["deadline_utc"].replace("Z", "+00:00"))
        if run_state["status"] == "COMPLETED" or datetime.now(UTC) >= deadline:
            state_store.mark_paper24h_status("COMPLETED")
            _write_paper24h_report(report_json_path, orchestrator, run_state, final=True)
            logger.info("24h paper validation already completed; report written to %s", report_json_path)
            return
    elif max_hours:
        deadline = datetime.now(UTC) + timedelta(hours=max_hours)

    await publisher.publish(
        "agent_status",
        build_risk_alert_embed(
            "Swift AI Daemon Started",
            f"Mode: `{mode}` | Exec: `{p4b_settings.execution_mode}` | Network: `testnet` | "
            f"Restarts: `{run_state['restart_count'] if run_state else 0}` | "
            f"Deadline: `{deadline.isoformat()[:19] if deadline else 'continuous'}`",
        ),
    )

    try:
        while True:
            cycle_res = await run_daemon_cycle(orchestrator, feed)
            logger.info("Daemon cycle: %s", cycle_res)
            if paper_24h and run_state is not None:
                _write_paper24h_report(report_json_path, orchestrator, run_state, final=False)
            if deadline and datetime.now(UTC) >= deadline:
                if paper_24h and run_state is not None:
                    state_store.mark_paper24h_status("COMPLETED")
                    _write_paper24h_report(report_json_path, orchestrator, run_state, final=True)
                    await publisher.publish(
                        "performance",
                        build_risk_alert_embed(
                            "24h Paper Validation Complete",
                            f"Report saved to `{report_json_path}`. No automatic transition to live execution.",
                        ),
                    )
                logger.info("Completed scheduled %s validation run.", mode)
                break
            await asyncio.sleep(poll_interval_seconds)
    finally:
        if discord_client is not None:
            await discord_client.close()
        if discord_task is not None:
            discord_task.cancel()


def _write_paper24h_report(
    report_path: Path,
    orchestrator: AutonomousAgentOrchestrator,
    run_state: dict[str, Any],
    *,
    final: bool,
) -> None:
    import json

    decisions = orchestrator.decision_service.store.list_decisions(limit=500)
    action_counts: dict[str, int] = {"ENTER": 0, "WAIT": 0, "REDUCE": 0, "REJECT": 0, "ABSTAIN": 0}
    genuine_gemini_calls = 0
    total_tokens = 0
    for d in decisions:
        action_counts[d.action] = action_counts.get(d.action, 0) + 1
        if d.provider == "gemini" and not d.is_mocked and not d.fail_closed_reason:
            genuine_gemini_calls += 1
        if d.total_tokens:
            total_tokens += int(d.total_tokens)

    payload = {
        "mode": "PAPER_24H",
        "live_execution_enabled": False,
        "status": "COMPLETED" if final else "RUNNING",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "run_state": run_state,
        "portfolio_comparison": orchestrator.compare_portfolios(),
        "decision_summary": {
            "total_decisions": len(decisions),
            "action_counts": action_counts,
            "genuine_gemini_calls": genuine_gemini_calls,
            "total_tokens": total_tokens,
        },
        "counterfactual_summary": orchestrator.decision_service.store.counterfactual_summary(),
        "risk_summary": orchestrator.get_risk_summary(),
    }
    report_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    base = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Swift AI Phase 4C Continuous Runtime Daemon.")
    parser.add_argument("--service-env", type=Path, default=base / ".env.service")
    parser.add_argument("--execution-env", type=Path, default=base / ".env.execution")
    parser.add_argument("--mode", choices=["paper-24h", "daemon"], default="paper-24h")
    parser.add_argument("--setup-channels", action="store_true", help="One-time private Discord channel setup")
    parser.add_argument("--poll-seconds", type=int, default=120)
    parser.add_argument("--max-hours", type=float, default=None)
    args = parser.parse_args()

    asyncio.run(
        run_service(
            service_env_path=args.service_env,
            execution_env_path=args.execution_env,
            mode=args.mode,
            setup_channels=args.setup_channels,
            poll_interval_seconds=args.poll_seconds,
            max_hours=args.max_hours,
        )
    )


if __name__ == "__main__":
    main()
