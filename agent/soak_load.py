"""100 concurrent crypto factual turns against the isolated release-soak API.

No Telegram poller or model provider is started. These are deterministic market
fast paths; Forex prompts are retained separately as non-gating fixtures.
"""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parent))

from trading_agent.api import SwiftChartAPI
from trading_agent.config import TradingAgentSettings
from trading_agent.service import TradingAgentService
from trading_agent.tools import SwiftChartReadOnlyTools

CRYPTO_SYMBOLS_PER_GATE = 20
UNSUPPORTED_SOAK_CRYPTO_SYMBOLS = frozenset({"0GUSDT"})  # lifecycle-only fixture has no agent price context


def build_crypto_questions(symbols, count=100):
    selected = [symbol for symbol in dict.fromkeys(symbols)
                if symbol not in UNSUPPORTED_SOAK_CRYPTO_SYMBOLS][:CRYPTO_SYMBOLS_PER_GATE]
    if len(selected) < CRYPTO_SYMBOLS_PER_GATE:
        raise ValueError('Release gate requires twenty supported API crypto symbols')
    return [f'{selected[index % len(selected)]} levels' for index in range(count)], selected


def non_gating_forex_questions():
    path = Path(__file__).with_name('forex_soak_questions.non_gating.json')
    fixture = json.loads(path.read_text())
    if fixture.get('gating') is not False:
        raise ValueError('Forex prompts must remain non-gating')
    return fixture['questions']


def run_load(origin, token, output, count=100):
    async def run():
        settings = replace(TradingAgentSettings.from_env(), api_base_url=origin, api_token=token,
                           allowed_user_ids=frozenset({1}), allowed_chat_ids=frozenset(),
                           state_path=Path(output)/'agent-sessions')
        api = SwiftChartAPI(origin, token, timeout=30)
        tools = SwiftChartReadOnlyTools(api=api, settings=settings)
        class NoProvider:
            def __getattr__(self, name):
                raise AssertionError('Offline factual questions must not invoke a provider')
        service = TradingAgentService(settings, tools=tools, orchestrator=NoProvider(), grok=NoProvider())
        catalog = await tools.get_markets()
        available = [row['symbol'] for row in catalog.get('crypto', [])]
        questions, symbols = build_crypto_questions(available, count)
        durations = []

        async def question(index, text):
            symbol = text.split(maxsplit=1)[0]
            started = monotonic()
            answer = await service.handle_message(chat_id=index+1, user_id=1, text=text)
            durations.append(monotonic()-started)
            return symbol in answer and 'SwiftChart snapshot:' in answer and 'Price:' in answer

        started = monotonic()
        results = await asyncio.gather(*(question(index, text) for index, text in enumerate(questions)))
        await api.close()
        return {'requested': count, 'concurrency_requested': count, 'answered': sum(results),
                'failures': len(results)-sum(results), 'passed': all(results),
                'elapsed_seconds': monotonic()-started, 'worst_seconds': max(durations),
                'p95_seconds': sorted(durations)[int((len(durations)-1)*.95)],
                'crypto_symbols': symbols, 'forex_symbols': [], 'provider_calls': 0,
                'mode': 'real-agent-crypto-factual-fast-path-over-http',
                'non_gating_forex_questions': len(non_gating_forex_questions())}
    return asyncio.run(run())
