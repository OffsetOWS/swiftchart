"""Optional one-time Discord private channel setup (explicit setup mode + permission check required)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from swift_ai.setup_credentials import (
    FORBIDDEN_IN_SERVICE,
    parse_env_file,
    write_restricted_env_file,
)

CHANNEL_SPECS: tuple[tuple[str, str, str], ...] = (
    ("agent_status", "agent-status", "DISCORD_CHANNEL_AGENT_STATUS"),
    ("incoming_signals", "incoming-signals", "DISCORD_CHANNEL_INCOMING_SIGNALS"),
    ("ai_decisions", "ai-decisions", "DISCORD_CHANNEL_AI_DECISIONS"),
    ("trade_execution", "trade-execution", "DISCORD_CHANNEL_TRADE_EXECUTION"),
    ("open_positions", "open-positions", "DISCORD_CHANNEL_OPEN_POSITIONS"),
    ("closed_trades", "closed-trades", "DISCORD_CHANNEL_CLOSED_TRADES"),
    ("rejected_trades", "rejected-trades", "DISCORD_CHANNEL_REJECTED_TRADES"),
    ("portfolio", "portfolio", "DISCORD_CHANNEL_PORTFOLIO"),
    ("performance", "performance", "DISCORD_CHANNEL_PERFORMANCE"),
    ("risk_alerts", "risk-alerts", "DISCORD_CHANNEL_RISK_ALERTS"),
    ("ask_swift", "ask-swift", "DISCORD_CHANNEL_ASK_SWIFT"),
)


async def ensure_private_channels(
    guild: Any,
    *,
    setup_mode: bool = False,
    category_name: str = "Swift AI",
    persist_env_path: Path | None = None,
) -> dict[str, Any]:
    """Create missing Swift AI channels, reuse existing ones, and optionally persist IDs to `.env.service`."""
    if not setup_mode:
        raise PermissionError("Channel setup requires explicit setup_mode=True (--setup-channels).")

    me = getattr(guild, "me", None)
    perms = getattr(me, "guild_permissions", None) if me is not None else None
    if not perms or not getattr(perms, "manage_channels", False):
        raise PermissionError(
            "Discord bot lacks 'Manage Channels' permission in this server. "
            "Grant 'Manage Channels' temporarily for one-time --setup-channels, or configure channel IDs manually."
        )

    existing_text = {
        str(getattr(ch, "name", "")).strip().lower(): ch
        for ch in getattr(guild, "text_channels", [])
    }
    category = next(
        (c for c in getattr(guild, "categories", []) if str(getattr(c, "name", "")).strip().lower() == category_name.lower()),
        None,
    )
    if category is None and hasattr(guild, "create_category"):
        category = await guild.create_category(category_name)

    created: list[str] = []
    reused: list[str] = []
    channel_ids: dict[str, int] = {}
    env_updates: dict[str, str] = {}

    for key, ch_name, env_var in CHANNEL_SPECS:
        ch = existing_text.get(ch_name)
        if ch is not None:
            reused.append(ch_name)
        else:
            ch = await guild.create_text_channel(ch_name, category=category)
            created.append(ch_name)
        cid = int(ch.id)
        channel_ids[key] = cid
        env_updates[env_var] = str(cid)

    if persist_env_path is not None:
        current = parse_env_file(persist_env_path)
        # Never allow execution secrets into .env.service
        for forbidden in FORBIDDEN_IN_SERVICE:
            current.pop(forbidden, None)
        current.update(env_updates)
        write_restricted_env_file(persist_env_path, current, forbidden_keys=FORBIDDEN_IN_SERVICE)

    return {
        "guild_id": int(guild.id),
        "created": created,
        "reused": reused,
        "channel_ids": channel_ids,
        "persisted_to": str(persist_env_path) if persist_env_path else None,
    }
