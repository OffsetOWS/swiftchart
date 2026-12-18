"""Hard testnet-only safety guard for Hyperliquid execution.

Unconditionally blocks mainnet endpoints, non-testnet network names, and invalid
signing/account configurations. Never permits mainnet execution.
"""

from __future__ import annotations

from urllib.parse import urlparse

HYPERLIQUID_TESTNET_HOST = "api.hyperliquid-testnet.xyz"
HYPERLIQUID_TESTNET_URL = f"https://{HYPERLIQUID_TESTNET_HOST}"
BLOCKED_MAINNET_HOSTS = frozenset({"api.hyperliquid.xyz", "hyperliquid.xyz", "app.hyperliquid.xyz"})


class MainnetBlockedError(RuntimeError):
    """Raised whenever any mainnet endpoint or non-testnet configuration is detected."""


def validate_testnet_endpoint(network: str, base_url: str) -> str:
    """Validate that network is strictly `testnet` and URL is strictly Hyperliquid Testnet HTTPS."""
    norm_net = str(network or "").strip().lower()
    if norm_net != "testnet":
        raise MainnetBlockedError(
            f"Execution blocked: EXECUTION_NETWORK must be 'testnet', got {network!r}. Mainnet is strictly disabled."
        )

    cleaned = str(base_url or "").strip().rstrip("/")
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if host in BLOCKED_MAINNET_HOSTS:
        raise MainnetBlockedError(
            f"Execution blocked: mainnet host '{host}' is strictly prohibited. Use {HYPERLIQUID_TESTNET_URL}."
        )
    if parsed.scheme != "https" or host != HYPERLIQUID_TESTNET_HOST:
        raise MainnetBlockedError(
            f"Execution blocked: Hyperliquid base URL must be '{HYPERLIQUID_TESTNET_URL}', got {base_url!r}."
        )
    return HYPERLIQUID_TESTNET_URL


def validate_signing_config(
    *,
    private_key: str,
    account_address: str,
    vault_address: str | None = None,
) -> tuple[str, str, str | None]:
    """Validate 32-byte hex signing key and target account/subaccount address format."""
    key = str(private_key or "").strip()
    raw_hex = key[2:] if key.startswith("0x") else key
    if len(raw_hex) != 64:
        raise ValueError("Hyperliquid testnet signing key must be a 32-byte hex private key.")
    try:
        int(raw_hex, 16)
    except ValueError as exc:
        raise ValueError("Hyperliquid testnet signing key is not valid hexadecimal.") from exc

    def _check_addr(addr: str | None, label: str) -> str | None:
        if not addr:
            return None
        cleaned = addr.strip()
        if not (cleaned.startswith("0x") and len(cleaned) == 42):
            raise ValueError(f"{label} must be a valid 0x-prefixed 40-hex EVM address.")
        try:
            int(cleaned[2:], 16)
        except ValueError as exc:
            raise ValueError(f"{label} is not valid hexadecimal.") from exc
        return cleaned

    acct = _check_addr(account_address, "account_address")
    vault = _check_addr(vault_address, "vault_address")
    if not acct and not vault:
        raise ValueError(
            "Hyperliquid Info queries require the master or subaccount address (never an empty or API-only address)."
        )
    return key, (vault or acct or ""), vault
