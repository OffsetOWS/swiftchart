"""Interactive local credential setup with strict service/execution separation.

Writes two separate 0600-permission files (both gitignored):
  1. `swift_ai/.env.service`   — Discord, Gemini/OpenRouter, SwiftChart read-only API token
                                 (ZERO Hyperliquid signing keys).
  2. `swift_ai/.env.execution` — Hyperliquid Testnet wallet address & API wallet private key
                                 (NEVER loaded by the AI/LLM process).

Secrets are read via `getpass.getpass()` and are NEVER printed to stdout/stderr.
Trading remains disabled (`SWIFT_AI_AUTONOMOUS_ENABLED=false`, `EXECUTION_MODE=paper`).
"""

from __future__ import annotations

import argparse
from getpass import getpass
import os
from pathlib import Path
import re

_ANSI_BRACKET_PASTE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z~]")


def sanitize_pasted_value(value: str) -> str:
    """Strip terminal bracketed-paste escape sequences (e.g. ESC[200~) and control chars."""
    cleaned = _ANSI_BRACKET_PASTE_RE.sub("", str(value or ""))
    return "".join(ch for ch in cleaned if 32 <= ord(ch) <= 126).strip()

SERVICE_KEYS = (
    "SWIFT_AI_ENABLED",
    "SWIFT_AI_PROVIDER",
    "SWIFT_AI_GEMINI_MODEL",
    "SWIFT_AI_GEMINI_ALLOW_PAID",
    "GEMINI_API_KEY",
    "SWIFTCHART_API_BASE_URL",
    "AGENT_INTERNAL_API_TOKEN",
    "HISTORICAL_INTELLIGENCE_STORE_PATH",
    "DISCORD_ENABLED",
    "DISCORD_BOT_TOKEN",
    "DISCORD_GUILD_ID",
    "DISCORD_OWNER_USER_ID",
)

EXECUTION_KEYS = (
    "SWIFT_AI_AUTONOMOUS_ENABLED",
    "EXPERIMENTAL_PORTFOLIOS_ENABLED",
    "EXECUTION_NETWORK",
    "EXECUTION_HYPERLIQUID_BASE_URL",
    "EXECUTION_EXCHANGE",
    "EXECUTION_MODE",
    "EXECUTION_LIVE_CONFIRM",
    "HL_TESTNET_WALLET_ADDRESS",
    "HL_TESTNET_API_PRIVATE_KEY",
)

# Forbidden cross-boundary keys
FORBIDDEN_IN_SERVICE = frozenset({"HL_TESTNET_API_PRIVATE_KEY", "TESTNET_API_PRIVATE_KEY", "HYPERLIQUID_PRIVATE_KEY", "HYPERLIQUID_API_SECRET"})
FORBIDDEN_IN_EXECUTION = frozenset({"GEMINI_API_KEY", "OPENROUTER_API_KEY", "DISCORD_BOT_TOKEN"})


def parse_env_file(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.is_file():
        return data
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        data[k.strip()] = v.strip()
    return data


def write_restricted_env_file(path: Path, values: dict[str, str], *, forbidden_keys: frozenset[str]) -> None:
    """Write key=value lines with chmod 0600 and enforce strict credential boundary."""
    leaked = forbidden_keys.intersection(values.keys())
    if leaked:
        raise ValueError(f"Credential boundary violation: {sorted(leaked)} not allowed in {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{k}={v}" for k, v in values.items()]
    content = "\n".join(lines) + "\n"
    # Create/overwrite with 0600 directly via os.open to avoid world-readable window
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, content.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)


def write_separated_credentials(
    base_dir: Path,
    *,
    service_values: dict[str, str],
    execution_values: dict[str, str],
) -> tuple[Path, Path]:
    service_path = base_dir / ".env.service"
    execution_path = base_dir / ".env.execution"

    svc = {
        "SWIFT_AI_ENABLED": "true",
        "SWIFT_AI_PROVIDER": "gemini",
        "SWIFT_AI_GEMINI_MODEL": "gemini-3.5-flash-lite",
        "SWIFT_AI_GEMINI_ALLOW_PAID": "false",
        "SWIFTCHART_API_BASE_URL": "http://127.0.0.1:8000",
        "DISCORD_ENABLED": "false",
        **service_values,
    }
    exe = {
        "SWIFT_AI_AUTONOMOUS_ENABLED": "false",
        "EXPERIMENTAL_PORTFOLIOS_ENABLED": "true",
        "EXECUTION_NETWORK": "testnet",
        "EXECUTION_HYPERLIQUID_BASE_URL": "https://api.hyperliquid-testnet.xyz",
        "EXECUTION_EXCHANGE": "hyperliquid",
        "EXECUTION_MODE": "paper",
        "EXECUTION_LIVE_CONFIRM": "false",
        **execution_values,
    }

    write_restricted_env_file(service_path, svc, forbidden_keys=FORBIDDEN_IN_SERVICE)
    write_restricted_env_file(execution_path, exe, forbidden_keys=FORBIDDEN_IN_EXECUTION)
    return service_path, execution_path


def run_interactive_setup(base_dir: Path) -> None:
    print("=== Swift AI Phase 4C Separated Credential Setup ===")
    print("Secrets are hidden during input and NEVER printed. Trading stays disabled (paper mode).")

    existing_svc = parse_env_file(base_dir / ".env.service")
    existing_exe = parse_env_file(base_dir / ".env.execution")

    def _ask_plain(label: str, existing: str) -> str:
        hint = f" [keep existing]" if existing else ""
        val = sanitize_pasted_value(input(f"{label}{hint}: "))
        return val if val else existing

    def _ask_secret(label: str, existing: str) -> str:
        hint = " [press Enter to keep existing]" if existing else ""
        val = sanitize_pasted_value(getpass(f"{label}{hint}: "))
        return val if val else existing

    svc_vals = dict(existing_svc)
    svc_vals["GEMINI_API_KEY"] = _ask_secret("Free-tier GEMINI_API_KEY", existing_svc.get("GEMINI_API_KEY", ""))
    svc_vals["AGENT_INTERNAL_API_TOKEN"] = _ask_secret("SwiftChart AGENT_INTERNAL_API_TOKEN", existing_svc.get("AGENT_INTERNAL_API_TOKEN", ""))
    svc_vals["HISTORICAL_INTELLIGENCE_STORE_PATH"] = _ask_plain(
        "HISTORICAL_INTELLIGENCE_STORE_PATH", existing_svc.get("HISTORICAL_INTELLIGENCE_STORE_PATH", "")
    )
    svc_vals["DISCORD_BOT_TOKEN"] = _ask_secret("Private DISCORD_BOT_TOKEN", existing_svc.get("DISCORD_BOT_TOKEN", ""))
    svc_vals["DISCORD_GUILD_ID"] = _ask_plain("Private DISCORD_GUILD_ID", existing_svc.get("DISCORD_GUILD_ID", ""))
    svc_vals["DISCORD_OWNER_USER_ID"] = _ask_plain("Owner DISCORD_OWNER_USER_ID", existing_svc.get("DISCORD_OWNER_USER_ID", ""))

    exe_vals = dict(existing_exe)
    exe_vals["HL_TESTNET_WALLET_ADDRESS"] = _ask_plain(
        "Hyperliquid Testnet Master Wallet Address (0x...)", existing_exe.get("HL_TESTNET_WALLET_ADDRESS", "")
    )
    exe_vals["HL_TESTNET_API_PRIVATE_KEY"] = _ask_secret(
        "Hyperliquid Testnet API Wallet Private Key (trade-only, 0x...)", existing_exe.get("HL_TESTNET_API_PRIVATE_KEY", "")
    )

    svc_path, exe_path = write_separated_credentials(base_dir, service_values=svc_vals, execution_values=exe_vals)
    print(f"\nSaved {svc_path} (mode {oct(svc_path.stat().st_mode & 0o777)})")
    print(f"Saved {exe_path} (mode {oct(exe_path.stat().st_mode & 0o777)})")
    print("Status summary (values redacted):")
    for label, val in (
        ("GEMINI_API_KEY", svc_vals.get("GEMINI_API_KEY")),
        ("DISCORD_BOT_TOKEN", svc_vals.get("DISCORD_BOT_TOKEN")),
        ("HL_TESTNET_WALLET_ADDRESS", exe_vals.get("HL_TESTNET_WALLET_ADDRESS")),
        ("HL_TESTNET_API_PRIVATE_KEY", exe_vals.get("HL_TESTNET_API_PRIVATE_KEY")),
    ):
        print(f"  {label}: {'[SET]' if val else '[EMPTY]'}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Interactive separated credential setup for Swift AI.")
    parser.add_argument("--dir", type=Path, default=Path(__file__).resolve().parent, help="Directory for .env.service and .env.execution")
    args = parser.parse_args()
    run_interactive_setup(args.dir)


if __name__ == "__main__":
    main()
