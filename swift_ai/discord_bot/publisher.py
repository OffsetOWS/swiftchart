"""Fault-isolated Discord publisher with editable live positions summary.

Discord outages, timeouts, or missing channel IDs NEVER raise into trading or
protective-stop management paths.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from swift_ai.runtime.config import Phase4BSettings
from swift_ai.runtime.state_store import RuntimeStateStore

logger = logging.getLogger(__name__)


class DiscordPublisher:
    """Async embed publisher with graceful failure isolation and single-message live editing."""

    def __init__(
        self,
        settings: Phase4BSettings,
        state_store: RuntimeStateStore,
        *,
        client: Any = None,
    ) -> None:
        self.settings = settings
        self.state_store = state_store
        self.client = client

    def _to_discord_embed(self, embed_dict: dict[str, Any]) -> Any:
        try:
            import discord

            return discord.Embed.from_dict(embed_dict)
        except ImportError:
            return embed_dict

    async def _resolve_channel(self, channel_id: int | None) -> Any | None:
        if not self.settings.discord_enabled or self.client is None or not channel_id:
            return None
        ch = self.client.get_channel(int(channel_id))
        if ch is None and hasattr(self.client, "fetch_channel"):
            ch = await asyncio.wait_for(
                self.client.fetch_channel(int(channel_id)),
                timeout=self.settings.discord_timeout_seconds,
            )
        return ch

    async def publish(self, channel_key: str, embed_dict: dict[str, Any]) -> bool:
        """Send an embed to a configured channel; returns False on failure without raising."""
        channel_id = getattr(self.settings.channels, channel_key, None)
        try:
            channel = await self._resolve_channel(channel_id)
            if channel is None:
                return False
            await asyncio.wait_for(
                channel.send(embed=self._to_discord_embed(embed_dict)),
                timeout=self.settings.discord_timeout_seconds,
            )
            return True
        except Exception as exc:
            logger.warning("Discord publish to %s failed (non-fatal): %s", channel_key, type(exc).__name__)
            return False

    async def upsert_live_positions(self, embed_dict: dict[str, Any]) -> bool:
        """Maintain a single editable live summary message in #open-positions (zero spam)."""
        channel_id = self.settings.channels.open_positions
        try:
            channel = await self._resolve_channel(channel_id)
            if channel is None:
                return False
            embed_obj = self._to_discord_embed(embed_dict)
            existing = self.state_store.get_live_message("open_positions")
            if existing and int(existing["channel_id"]) == int(channel_id):
                try:
                    msg = await asyncio.wait_for(
                        channel.fetch_message(int(existing["message_id"])),
                        timeout=self.settings.discord_timeout_seconds,
                    )
                    await asyncio.wait_for(
                        msg.edit(embed=embed_obj),
                        timeout=self.settings.discord_timeout_seconds,
                    )
                    self.state_store.set_live_message("open_positions", int(channel_id), int(msg.id))
                    return True
                except Exception:
                    # Message deleted or inaccessible — fall through and create a fresh one
                    pass
            sent = await asyncio.wait_for(
                channel.send(embed=embed_obj),
                timeout=self.settings.discord_timeout_seconds,
            )
            self.state_store.set_live_message("open_positions", int(channel_id), int(sent.id))
            return True
        except Exception as exc:
            logger.warning("Discord live positions upsert failed (non-fatal): %s", type(exc).__name__)
            return False
