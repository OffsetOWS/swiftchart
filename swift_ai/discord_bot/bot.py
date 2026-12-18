"""Private Discord bot with owner+guild access lock and confirmation gates for sensitive commands."""

from __future__ import annotations

import logging
from typing import Any

from swift_ai.discord_bot.embeds import (
    build_comparison_embed,
    build_open_positions_embed,
    build_risk_alert_embed,
    redact_secrets,
)
from swift_ai.runtime.config import Phase4BSettings

logger = logging.getLogger(__name__)

SENSITIVE_CONFIRM_PHRASE = "CONFIRM"


class CommandController:
    """Testable command handler backing all 12 Discord slash commands with strict auth & confirmation."""

    def __init__(self, settings: Phase4BSettings, orchestrator: Any) -> None:
        self.settings = settings
        self.orchestrator = orchestrator

    def is_authorized(self, *, user_id: int | None, guild_id: int | None) -> bool:
        """Strictly require configured owner Discord user ID AND private server (guild) ID."""
        if not self.settings.discord_owner_user_id or not self.settings.discord_guild_id:
            return False
        if user_id is None or guild_id is None:
            return False
        return int(user_id) == int(self.settings.discord_owner_user_id) and int(guild_id) == int(self.settings.discord_guild_id)

    async def handle_command(
        self,
        command: str,
        *,
        user_id: int | None,
        guild_id: int | None,
        confirm: str | None = None,
        question: str | None = None,
    ) -> dict[str, Any]:
        if not self.is_authorized(user_id=user_id, guild_id=guild_id):
            return {"ok": False, "text": "Access denied: restricted to configured owner and private server."}

        cmd = command.lstrip("/").strip().lower()
        if cmd == "status":
            st = self.orchestrator.get_status_summary()
            return {"ok": True, "text": redact_secrets(f"Status: `{st['status']}` | Mode: `{st['mode']}` | Network: `{st['network']}` | Pending C2: `{st['pending_c2']}`")}
        if cmd == "balance":
            st = self.orchestrator.get_status_summary()
            return {"ok": True, "text": f"Portfolio D Testnet Balance: `${st['balance']:,.2f}` | MTM DD: `{st['mtm_drawdown_percent']:.2f}%`"}
        if cmd == "positions":
            st = self.orchestrator.get_status_summary()
            embed = build_open_positions_embed(st["open_positions"], balance=st["balance"], mtm_dd_pct=st["mtm_drawdown_percent"], status=st["status"])
            return {"ok": True, "embed": embed}
        if cmd == "trades":
            trades = self.orchestrator.list_recent_trades(limit=10)
            lines = [f"• `{t['symbol']}` {t['side']} {t['status']} pnl=`{t.get('final_pnl')}`" for t in trades] or ["No trades recorded yet."]
            return {"ok": True, "text": redact_secrets("\n".join(lines))}
        if cmd == "decisions":
            decs = self.orchestrator.list_recent_decisions(limit=10)
            lines = [f"• `{d.symbol}` {d.direction} → **{d.action}** (`{d.size_multiplier:.2f}x`, {d.evidence_quality})" for d in decs] or ["No AI decisions yet."]
            return {"ok": True, "text": redact_secrets("\n".join(lines))}
        if cmd == "performance":
            comp = self.orchestrator.compare_portfolios()
            d_live = comp["D_live"]
            return {"ok": True, "text": f"Portfolio D Live: trades=`{d_live['total_trades']}`, WR=`{d_live['win_rate_pct']:.1f}%`, Net R=`{d_live['net_r']:+.3f}R`"}
        if cmd == "compare":
            return {"ok": True, "embed": build_comparison_embed(self.orchestrator.compare_portfolios())}
        if cmd == "risk":
            r = self.orchestrator.get_risk_summary()
            return {
                "ok": True,
                "text": (
                    f"Risk Caps (Testnet D): max/trade=`{r['max_risk_per_trade_percent']}%` | "
                    f"open=`{r['current_open_risk_percent']:.2f}%/{r['max_combined_open_risk_percent']}%` | "
                    f"daily PnL=`${r['daily_pnl']:+.2f}` (cap `{r['max_daily_loss_percent']}%`) | "
                    f"weekly PnL=`${r['weekly_pnl']:+.2f}` (cap `{r['max_weekly_loss_percent']}%`) | "
                    f"MTM DD=`{r['mtm_drawdown_percent']:.2f}%/{r['max_drawdown_percent']}%` | max lev=`{r['max_leverage']}x`"
                ),
            }
        if cmd == "ask":
            q = (question or "").strip()
            if not q:
                return {"ok": False, "text": "Provide a question for `/ask`."}
            ans = await self.orchestrator.answer_read_only_question(q)
            return {"ok": True, "text": redact_secrets(ans)}

        # Sensitive operational commands require explicit confirmation phrase
        if cmd in {"pause", "resume", "emergency-stop"}:
            if str(confirm or "").strip().upper() != SENSITIVE_CONFIRM_PHRASE:
                return {
                    "ok": False,
                    "requires_confirmation": True,
                    "text": f"Confirmation required: re-run `/{cmd} confirm:CONFIRM` to execute.",
                }
            if cmd == "pause":
                res = await self.orchestrator.pause()
                return {"ok": True, "text": f"Portfolio D paused (`{res['status']}`)."}
            if cmd == "resume":
                res = await self.orchestrator.resume()
                return {"ok": True, "text": f"Portfolio D resumed (`{res['status']}`)."}
            if cmd == "emergency-stop":
                res = await self.orchestrator.emergency_stop()
                return {
                    "ok": True,
                    "embed": build_risk_alert_embed(
                        "Emergency Stop Executed",
                        f"Status: `{res['status']}` | Closed positions: `{len(res.get('closed_positions', []))}`",
                    ),
                }

        return {"ok": False, "text": f"Unknown command: `/{cmd}`"}


def create_discord_bot(settings: Phase4BSettings, orchestrator: Any):
    """Build a configured `discord.py` client with all 12 guild-scoped slash commands."""
    import discord
    from discord import app_commands

    intents = discord.Intents.default()
    client = discord.Client(intents=intents)
    tree = app_commands.CommandTree(client)
    controller = CommandController(settings, orchestrator)
    guild_obj = discord.Object(id=int(settings.discord_guild_id)) if settings.discord_guild_id else None

    async def _reply(interaction: discord.Interaction, result: dict[str, Any]) -> None:
        if "embed" in result:
            await interaction.response.send_message(embed=discord.Embed.from_dict(result["embed"]), ephemeral=True)
        else:
            await interaction.response.send_message(result.get("text", "Done."), ephemeral=True)

    for simple_cmd in ("status", "balance", "positions", "trades", "decisions", "performance", "compare", "risk"):
        def _make_handler(name: str):
            async def _handler(interaction: discord.Interaction):
                res = await controller.handle_command(
                    name, user_id=interaction.user.id, guild_id=interaction.guild_id
                )
                await _reply(interaction, res)
            return _handler

        tree.add_command(
            app_commands.Command(name=simple_cmd, description=f"Swift AI {simple_cmd}", callback=_make_handler(simple_cmd)),
            guild=guild_obj,
        )

    @tree.command(name="ask", description="Ask Swift AI a read-only question", guild=guild_obj)
    async def ask_cmd(interaction: discord.Interaction, question: str):
        res = await controller.handle_command(
            "ask", user_id=interaction.user.id, guild_id=interaction.guild_id, question=question
        )
        await _reply(interaction, res)

    for sensitive_cmd in ("pause", "resume", "emergency-stop"):
        def _make_sensitive(name: str):
            async def _handler(interaction: discord.Interaction, confirm: str = ""):
                res = await controller.handle_command(
                    name, user_id=interaction.user.id, guild_id=interaction.guild_id, confirm=confirm
                )
                await _reply(interaction, res)
            return _handler

        tree.add_command(
            app_commands.Command(
                name=sensitive_cmd,
                description=f"Sensitive: /{sensitive_cmd} (requires confirm=CONFIRM)",
                callback=_make_sensitive(sensitive_cmd),
            ),
            guild=guild_obj,
        )

    @client.event
    async def on_ready():
        if guild_obj is not None:
            await tree.sync(guild=guild_obj)
        logger.info("Swift AI Discord bot ready as %s", client.user)

    return client, tree, controller
