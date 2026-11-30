import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from soak_load import build_crypto_questions, non_gating_forex_questions


def test_release_gate_uses_100_crypto_levels_questions():
    symbols = ['0GUSDT', *[f'COIN{i}USDT' for i in range(25)]]
    questions, selected = build_crypto_questions(symbols, 100)
    assert len(questions) == 100
    assert selected == symbols[1:21]
    assert '0GUSDT' not in selected
    assert all(text.endswith(' levels') for text in questions)
    assert all(questions.count(f'{symbol} levels') == 5 for symbol in selected)
    assert not any(text.startswith(('EUR', 'GBP', 'USD', 'AUD', 'NZD')) for text in questions)


def test_forex_levels_questions_are_kept_out_of_the_gate():
    questions = non_gating_forex_questions()
    assert len(questions) == 50
    assert len({row['pair'] for row in questions}) == 10
    assert all(row['question'] == f"{row['pair']} levels" for row in questions)
    assert all(sum(item['pair'] == row['pair'] for item in questions) == 5 for row in questions)
    fixture = json.loads(Path('agent/forex_soak_questions.non_gating.json').read_text())
    assert fixture['gating'] is False
