"""User-facing explanations of recorded qualification, without changing decisions."""
from app.sentinel.qualification import metric_tier, number


def qualification_explanation(asset, settings):
    stale = bool(asset.get('stale'))
    qualified = asset.get('qualified') is True and not stale and asset.get('state') in ('ESTABLISHED', 'EMERGING')
    symbol = asset.get('symbol') or 'this token'
    candidate = asset.get('candidate_tier')
    if candidate not in ('ESTABLISHED', 'EMERGING', 'WATCHLIST'):
        candidate = metric_tier(asset, settings)[0]
    policy = getattr(settings, f'sentinel_{candidate.lower()}') if candidate in ('ESTABLISHED', 'EMERGING', 'WATCHLIST') else settings.sentinel_watchlist
    checks = []

    def metric(title, field, minimum, describe, unit='usd'):
        value = number(asset.get(field))
        display = (f'${value:,.0f}' if unit == 'usd' else f'{value:,.0f} days') if value is not None else None
        threshold = f'${minimum:,.0f}' if unit == 'usd' else f'{minimum:,.0f} days'
        status = 'unavailable' if stale or value is None else 'passed' if value >= minimum else 'failed'
        text = (f'The pool was last recorded as {display} old. ' if unit == 'days' else f'{display} was last recorded. ') if display else 'This measurement is unavailable. '
        text += f'The requirement for this asset is at least {threshold}. {describe}'
        if stale:
            text += ' The data is out of date, so this check cannot currently be confirmed.'
        group = 'Trading Activity' if field == 'volume_24h_usd' else 'Historical Data Quality' if field == 'pool_age_days' else 'Market Quality'
        checks.append({'title':title, 'status':status, 'text':text, 'group':group,
            'observed':value,'required':minimum,'unit':unit})

    metric('24-hour trading volume', 'volume_24h_usd', max(settings.sentinel_min_volume_usd, policy.volume),
        'This is the dollar value traded in the selected Solana pool over 24 hours.')
    metric('Available liquidity', 'liquidity_usd', policy.liquidity,
        'Liquidity is the value held in the pool used for this analysis; it is separate from trading volume.')
    metric('Market capitalization', 'market_cap_usd', policy.market_cap,
        'This measures the value of circulating tokens. The value of all possible future tokens is not used as a substitute.')
    metric('Pool history', 'pool_age_days', policy.age_days,
        'Pool age shows how long this trading pool has existed.', unit='days')
    transactions = number(asset.get('transactions_24h'))
    checks.append({'title':'Recent buying and selling',
        'group':'Trading Activity', 'observed':transactions, 'required':0, 'unit':'transactions',
        'status':'unavailable' if stale or transactions is None else 'passed' if transactions > 0 else 'failed',
        'text':f'{transactions:,.0f} transactions were recorded in the last 24 hours. Sentinel requires actual recent trading activity.'
            if transactions is not None else 'Recent transaction activity is unavailable and cannot be confirmed.'})

    reasons = [str(reason) for reason in asset.get('qualification_reasons', [])]
    names = {'1h':'Hourly', '4h':'Four-hour', '1d':'Daily'}
    chart_parts, enough = [], True
    for frame, required in (('1h',260), ('4h',260), ('1d',220)):
        count = len((asset.get('candles') or {}).get(frame, []))
        enough = enough and count >= required
        chart_parts.append(f'{names[frame]}: {count} of {required} completed candles')
    candle_issue = any(any(word in reason.lower() for word in ('candle', 'chart', 'technical analysis')) for reason in reasons)
    chart_status = 'unavailable' if stale else 'passed' if enough and not candle_issue else 'pending'
    chart_text = '. '.join(chart_parts) + '. '
    chart_text += 'Enough completed history is needed to assess the longer-term trend, using real trading intervals.'
    if any('gaps' in reason.lower() for reason in reasons):
        chart_text += ' Some candle intervals are missing, so the history does not pass the continuity check.'
    if any('candles are stale' in reason.lower() for reason in reasons):
        chart_text += ' Some chart history is out of date.'
    if enough and any('lack sustained trading' in reason.lower() for reason in reasons):
        chart_text += ' Recent candles do not show consistent trading activity.'
    checks.append({'title':'Chart history', 'status':chart_status, 'text':chart_text, 'group':'Historical Data Quality',
        'observed':{frame:len((asset.get('candles') or {}).get(frame,[])) for frame in names},
        'required':{'1h':260,'4h':260,'1d':220}, 'unit':'candles'})
    observation_issues = ('sustained liquidity','previous liquidity','previous volume','previous observations','has not remained','have not remained','critical liquidity')
    consistency_passed = qualified or (bool(asset.get('technical_checked_at')) and asset.get('candidate_tier') in ('ESTABLISHED','EMERGING')
        and not any(any(term in reason.lower() for term in observation_issues) for reason in reasons))
    checks.append({'title':'Consistency over time', 'group':'Market Quality', 'status':'unavailable' if stale else 'passed' if consistency_passed else 'pending',
        'text':'Repeated observations confirmed that liquidity and volume remained above the required levels.' if consistency_passed
            else 'A completed qualification must confirm that liquidity and volume stay above the required levels across separate observations. This is not yet confirmed for the current qualification.'})

    security = asset.get('security') or {}
    if security.get('status') == 'provider_reported':
        restricted = security.get('honeypot')
        restriction_reported = restricted is True or restricted == 'true'
        restriction_clear = restricted is False or restricted == 'false'
        checks.append({'title':'Trading restrictions','group':'Token Security',
            'required_for_qualification':restriction_reported,
            'status':'unavailable' if stale or not (restriction_reported or restriction_clear) else 'failed' if restriction_reported else 'passed',
            'text':'The provider reports a trading restriction.' if restriction_reported else 'The provider reports no honeypot restriction. This is a limited provider check, not a token safety guarantee.' if restriction_clear else 'The provider has not confirmed the token trading-restriction status. Missing optional security metadata is not itself a failed admission check.'})
    if any('automatic admission' in reason.lower() for reason in reasons):
        checks.append({'title':'Final eligibility review','group':'Strategy Compatibility','status':'unavailable' if stale else 'pending',
            'text':'Eligibility for automatic technical scanning has not been approved. This token remains on Watchlist even when its available market checks pass.'})
    checks.append({'title':'Technical scan eligibility','group':'Strategy Compatibility','required_for_qualification':False,'status':'passed' if qualified else 'unavailable' if stale else 'pending',
        'text':'Eligible for technical scanning. Qualification is separate from a trading decision.' if qualified else 'Technical scanning requires fresh data and completed asset qualification. Watchlist status is not a bearish market assessment.'})

    blockers = []
    for reason in reasons:
        lower = reason.lower()
        if 'critical liquidity' in lower:
            blockers.append('Pool liquidity fell sharply compared with an earlier observation. Sentinel has excluded the asset until it can be reassessed.')
        elif 'price consistency' in lower:
            blockers.append('Prices across the available liquid pools are inconsistent or cannot be verified. Sentinel cannot confirm a reliable price for this setup.')
        elif 'honeypot' in lower:
            blockers.append('The data provider reports a token trading restriction. This prevents the asset from qualifying.')
        elif 'candle token identity' in lower:
            blockers.append('The chart data could not be verified as belonging to this exact token, so it cannot be used for analysis.')
        elif 'technical analysis is temporarily unavailable' in lower:
            blockers.append('Technical analysis could not be completed, so no trading setup is currently confirmed.')

    if stale:
        title, intro = 'Qualification needs fresh data', 'The last market readings are out of date. Previous qualification and trading setups cannot be treated as current.'
    elif qualified:
        title = f'Why {symbol} qualified'
        intro = f'{symbol} passed Sentinel’s required market, chart-history and consistency checks. It is eligible for technical analysis. A trade setup still requires its own confirmed entry conditions.'
    elif asset.get('state') == 'WATCHLIST':
        title = f'Why {symbol} is on Watchlist'
        intro = f'{symbol} meets the basic market requirements, but it has not completed every requirement for full qualification. The checks below show what is supported by the available data.'
    else:
        title = f'Why {symbol} is not qualified'
        intro = f'{symbol} has not passed all of Sentinel’s requirements. The failed or incomplete checks below explain why it is not eligible for a trading setup.'
    pending = [check['title'] for check in checks if check['status'] != 'passed' and check.get('required_for_qualification') is not False]
    return {'qualified':qualified, 'stale':stale, 'updated_at':asset.get('updated_at'), 'title':title, 'intro':intro, 'checks':checks,
        'pending_requirements':pending,
        'blockers':list(dict.fromkeys(blockers)),
        'next_step':'Qualification describes the asset. The selected chart timeframe determines whether a confirmed trading setup is available.' if qualified
            else 'This is not a confirmed trade setup. Sentinel will reassess the asset when fresh market and chart data are available.'}
