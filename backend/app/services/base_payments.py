from dataclasses import dataclass
from datetime import UTC, datetime
import logging
import re

import httpx

from app.services.payment_config import BASE_USDC, PaymentSettings


TRANSFER_TOPIC = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
HASH = re.compile(r'^0x[0-9a-fA-F]{64}$')
ADDRESS = re.compile(r'^0x[0-9a-fA-F]{40}$')


class BaseUnavailableError(RuntimeError):
    pass


class _HideRpcUrl(logging.Filter):
    def __init__(self, rpc_url: str):
        super().__init__()
        self.url = str(httpx.URL(rpc_url))

    def filter(self, record: logging.LogRecord) -> bool:
        # httpx logs full request URLs at INFO; provider keys often live in the
        # URL path/query. Preserve transaction decisions, hide just this URL.
        message = record.getMessage()
        if self.url in message:
            record.msg, record.args = message.replace(self.url, '[Base RPC]'), ()
        return True


@dataclass
class Evidence:
    status: str
    reason: str | None = None
    received_amount: str | None = None
    sender_wallet: str | None = None
    block_number: int | None = None
    block_timestamp: str | None = None


class BasePaymentVerifier:
    def __init__(self, client: httpx.AsyncClient, settings: PaymentSettings):
        self.client, self.settings = client, settings
        self.sequence = 0

    async def rpc(self, method: str, params: list):
        self.sequence += 1
        rpc_logger = logging.getLogger('httpx')
        redactor = None
        try:
            redactor = _HideRpcUrl(self.settings.base_rpc_url.get_secret_value())
            rpc_logger.addFilter(redactor)
            response = await self.client.post(self.settings.base_rpc_url.get_secret_value(),
                timeout=self.settings.payments_request_timeout_seconds,
                json={'jsonrpc': '2.0', 'id': self.sequence, 'method': method, 'params': params})
            response.raise_for_status()
            body = response.json()
            if body.get('error') or body.get('id') != self.sequence or 'result' not in body:
                raise ValueError('Invalid RPC response')
            return body['result']
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, AttributeError) as exc:
            # Do not expose RPC URLs, which may contain provider credentials.
            raise BaseUnavailableError('Base RPC is unavailable. Retry this hash shortly.') from exc
        finally:
            if redactor is not None:
                rpc_logger.removeFilter(redactor)

    async def verify(self, tx_hash: str) -> Evidence:
        if (self.settings.base_usdc_address.lower() != BASE_USDC
            or not ADDRESS.fullmatch(self.settings.payment_wallet)
            or not self.settings.base_rpc_url.get_secret_value()):
            raise BaseUnavailableError('Base payment verification is not configured correctly.')
        try:
            if int(await self.rpc('eth_chainId', []), 16) != 8453:
                raise BaseUnavailableError('The configured RPC is not Base mainnet.')
            receipt = await self.rpc('eth_getTransactionReceipt', [tx_hash])
            if receipt is None:
                return Evidence('pending', 'Transaction is not mined yet. Resubmit this hash to retry.')
            if receipt.get('transactionHash', '').lower() != tx_hash:
                return Evidence('needs_review', 'RPC receipt does not match the submitted transaction.')
            if int(receipt['status'], 16) != 1:
                return Evidence('rejected', 'Transaction failed on Base.')
            number = int(receipt['blockNumber'], 16)
            block = await self.rpc('eth_getBlockByNumber', [hex(number), False])
            if (not block or not HASH.fullmatch(receipt['blockHash'])
                or block.get('hash', '').lower() != receipt['blockHash'].lower()
                or int(block['number'], 16) != number):
                return Evidence('pending', 'Receipt is not in the canonical Base block. Retry shortly.')
            mined_at = datetime.fromtimestamp(int(block['timestamp'], 16), UTC).isoformat()
            latest = int(await self.rpc('eth_blockNumber', []), 16)
            if latest - number + 1 < self.settings.base_min_confirmations:
                return Evidence('pending', 'Waiting for Base confirmations. Resubmit this hash to retry.',
                                block_number=number, block_timestamp=mined_at)

            total, senders, usdc_transfer = 0, set(), False
            for log in receipt['logs']:
                if log.get('address', '').lower() != BASE_USDC:
                    continue
                topics = log.get('topics', [])
                if not topics or topics[0].lower() != TRANSFER_TOPIC:
                    continue
                if (log.get('removed') or len(topics) != 3 or any(not HASH.fullmatch(t) for t in topics)
                    or any(t[2:26] != '0' * 24 for t in topics[1:]) or not HASH.fullmatch(log['data'])):
                    return Evidence('needs_review', 'Malformed USDC transfer log.', block_number=number, block_timestamp=mined_at)
                usdc_transfer = True
                if ('0x' + topics[2][-40:]).lower() == self.settings.payment_wallet.lower():
                    total += int(log['data'], 16)
                    senders.add(('0x' + topics[1][-40:]).lower())
            if total >= 10**20:
                return Evidence('needs_review', 'Received amount exceeds the supported payment range.', block_number=number, block_timestamp=mined_at)
            amount = f'{total // 1_000_000}.{total % 1_000_000:06d}'
            sender = next(iter(senders)) if len(senders) == 1 else None
            result = Evidence('verified', received_amount=amount, sender_wallet=sender,
                              block_number=number, block_timestamp=mined_at)
            if not usdc_transfer:
                result.status, result.reason = 'needs_review', 'No native Base USDC Transfer log was found (wrong token).'
            elif not senders:
                result.status, result.reason = 'needs_review', 'USDC was not sent to the payment wallet (wrong recipient).'
            # A caller's wallet hint is not proof of ownership. Derive the
            # sender from logs and credit the matched intent owner regardless
            # of that hint, so a third party cannot force a valid hash to review.
            return result
        except BaseUnavailableError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
            raise BaseUnavailableError('Base returned incomplete payment data. Retry this hash shortly.') from exc
