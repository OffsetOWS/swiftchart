from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


# Circle mainnet list, verified 2026-11-30:
# https://developers.circle.com/stablecoins/usdc-contract-addresses
BASE_USDC = '0x833589fcd6edb6e08f4c7c32d4f71b54bda02913'


class PaymentSettings(BaseSettings):
    supabase_url: str = ''
    supabase_anon_key: SecretStr = SecretStr('')
    supabase_service_role_key: SecretStr = SecretStr('')
    admin_user_ids: str = ''
    base_rpc_url: SecretStr = SecretStr('')
    base_usdc_address: str = BASE_USDC
    base_min_confirmations: int = Field(default=3, ge=1)
    payment_wallet: str = ''
    telegram_bot_username: str = ''
    admin_telegram_chat_id: str = ''
    telegram_bot_token: SecretStr = SecretStr('')
    trading_agent_telegram_bot_token: SecretStr = SecretStr('')
    app_base_url: str = 'https://swiftchart.xyz'
    payments_user_rate_limit_per_minute: int = Field(default=30, ge=1)
    payments_ip_rate_limit_per_minute: int = Field(default=60, ge=1)
    payments_request_timeout_seconds: float = Field(default=10, gt=0, le=60)
    # Launch is Basic only. Pro (with Agent Swift) stays unsellable until this is turned on.
    pro_plan_enabled: bool = False

    model_config = SettingsConfigDict(env_file='.env', extra='ignore')

    def is_admin(self, user_id: str) -> bool:
        return user_id in {item.strip() for item in self.admin_user_ids.split(',') if item.strip()}


@lru_cache
def get_payment_settings() -> PaymentSettings:
    return PaymentSettings()
