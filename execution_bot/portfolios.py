"""Isolated 4-portfolio experimental registry (A, B, C, D) plus backward-compatible 'default'."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from execution_bot.config import ExecutionSettings

PortfolioId = Literal["default", "A", "B", "C", "D"]
VALID_PORTFOLIO_IDS = frozenset({"default", "A", "B", "C", "D"})


@dataclass(frozen=True)
class PortfolioSpec:
    portfolio_id: str
    name: str
    tp_profile: Literal["staggered_1_2_3r", "single_3r"]
    delayed_entry: bool
    require_btc_5d_aligned: bool
    allow_ai_size_modulation: bool
    account_address: str = ""
    vault_address: str | None = None
    signing_key: str = ""
    starting_balance: float = 9000.0
    base_risk_percent: float = 1.0
    max_risk_percent: float = 2.0
    max_open_trades: int = 3
    max_daily_loss_percent: float = 5.0
    max_drawdown_percent: float = 15.0
    max_combined_open_risk_percent: float = 6.0


def normalize_portfolio_id(portfolio_id: str | None) -> str:
    raw = str(portfolio_id or "default").strip()
    if raw.lower() == "default":
        return "default"
    upper = raw.upper()
    if upper not in VALID_PORTFOLIO_IDS:
        raise ValueError(f"Unsupported portfolio_id {portfolio_id!r}; expected one of {sorted(VALID_PORTFOLIO_IDS)}.")
    return upper


def get_portfolio_spec(portfolio_id: str | None, settings: ExecutionSettings) -> PortfolioSpec:
    pid = normalize_portfolio_id(portfolio_id)
    if pid == "default":
        return PortfolioSpec(
            portfolio_id="default",
            name="Default Production Paper/Execution",
            tp_profile="staggered_1_2_3r",
            delayed_entry=False,
            require_btc_5d_aligned=False,
            allow_ai_size_modulation=False,
            account_address=settings.effective_hyperliquid_wallet_address,
            vault_address=None,
            signing_key=settings.effective_hyperliquid_signing_secret,
            starting_balance=settings.starting_balance,
            base_risk_percent=settings.base_risk_percent,
            max_risk_percent=settings.max_risk_percent,
            max_open_trades=settings.max_open_trades,
            max_daily_loss_percent=settings.max_daily_loss_percent,
            max_drawdown_percent=settings.max_drawdown_percent,
            max_combined_open_risk_percent=settings.max_combined_open_risk_percent,
        )

    shared_key = settings.testnet_api_private_key or settings.effective_hyperliquid_signing_secret
    specs_meta = {
        "A": (
            "Original SwiftChart",
            "staggered_1_2_3r",
            False,
            False,
            False,
            settings.testnet_portfolio_a_account_address,
            settings.testnet_portfolio_a_vault_address,
            settings.testnet_portfolio_a_private_key or shared_key,
        ),
        "B": (
            "C2 Delayed Entry + 3R",
            "single_3r",
            True,
            False,
            False,
            settings.testnet_portfolio_b_account_address,
            settings.testnet_portfolio_b_vault_address,
            settings.testnet_portfolio_b_private_key or shared_key,
        ),
        "C": (
            "C2 + BTC 5-Day Alignment",
            "single_3r",
            True,
            True,
            False,
            settings.testnet_portfolio_c_account_address,
            settings.testnet_portfolio_c_vault_address,
            settings.testnet_portfolio_c_private_key or shared_key,
        ),
        "D": (
            "Strategy C + Swift AI Risk Modulation",
            "single_3r",
            True,
            True,
            True,
            settings.testnet_portfolio_d_account_address,
            settings.testnet_portfolio_d_vault_address,
            settings.testnet_portfolio_d_private_key or shared_key,
        ),
    }
    name, tp_prof, delayed, req_btc, allow_ai, acct, vault, key = specs_meta[pid]
    return PortfolioSpec(
        portfolio_id=pid,
        name=name,
        tp_profile=tp_prof,  # type: ignore[arg-type]
        delayed_entry=delayed,
        require_btc_5d_aligned=req_btc,
        allow_ai_size_modulation=allow_ai,
        account_address=acct or vault,
        vault_address=vault or None,
        signing_key=key,
        starting_balance=settings.starting_balance,
        base_risk_percent=settings.base_risk_percent,
        max_risk_percent=settings.max_risk_percent,
        max_open_trades=settings.max_open_trades,
        max_daily_loss_percent=settings.max_daily_loss_percent,
        max_drawdown_percent=settings.max_drawdown_percent,
        max_combined_open_risk_percent=settings.max_combined_open_risk_percent,
    )
