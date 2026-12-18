from execution_bot.config import get_execution_settings
from execution_bot.exchanges.base import ExecutionExchange
from execution_bot.exchanges.hyperliquid import HyperliquidExecutionExchange
from execution_bot.exchanges.mock import MockExchange
from execution_bot.portfolios import PortfolioSpec


def get_execution_exchange(
    name: str | None = None,
    *,
    portfolio_spec: PortfolioSpec | None = None,
) -> ExecutionExchange:
    selected = (name or get_execution_settings().execution_exchange).lower()
    if selected == "hyperliquid":
        return HyperliquidExecutionExchange(portfolio_spec=portfolio_spec)
    if selected == "mock":
        return MockExchange()
    raise ValueError(f"Unsupported execution exchange: {selected}")
