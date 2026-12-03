"""Deterministic interpretation of existing decisions. Cannot approve a trade."""
import hashlib
import json
import re

from app.sentinel.qualification import number

EXPLANATION_VERSION = 'sentinel-research-v1'


def dump(value):
    return value.model_dump(mode='json') if hasattr(value, 'model_dump') else value if isinstance(value, dict) else {}


def price(value):
    return 'unavailable' if number(value) is None else ('$'+f'{value:,.12f}').rstrip('0').rstrip('.')


def human(value):
    return str(value or 'Not recorded').replace('HTF_', '').replace('_', ' ').capitalize()


def description(value):
    return value if isinstance(value,str) and value.strip().lower() not in ('','unknown','not recorded') else None


def levels(idea):
    entry = idea.get('entry_zone') or []
    values = [*entry, idea.get('stop_loss'), idea.get('take_profit_1'), idea.get('take_profit_2')]
    if len(entry) != 2 or any(number(v) is None or number(v) <= 0 for v in values):
        return None
    low, high, stop, first, second = map(float, values)
    if not (stop < low <= high < first <= second):
        return None
    midpoint = (low+high)/2
    return {'entry_zone':[low,high], 'stop_loss':stop, 'take_profit_1':first, 'take_profit_2':second,
        'rr1':(first-midpoint)/(midpoint-stop), 'rr2':(second-midpoint)/(midpoint-stop),
        'rr_basis':'Entry-zone midpoint; price distance before fees and slippage.'}


def target_basis(idea, record):
    """Explain a calculation only when its outputs match the stored levels."""
    import math
    from app.strategy.support_resistance import average_true_range
    bars = record.get('_dataframe')
    first, second = idea.get('take_profit_1'), idea.get('take_profit_2')
    if idea.get('setup_family') in ('trend_continuation','breakout','regime_transition') and bars is not None and len(bars) and number(first) is not None and number(second) is not None:
        atr = average_true_range(bars)
        close = float(bars.close.iloc[-1])
        if math.isclose(first, round(close+2*atr,6), abs_tol=0.00000051, rel_tol=0) and math.isclose(second,round(close+3.8*atr,6),abs_tol=0.00000051, rel_tol=0):
            return f'The engine calculated TP1 at the analysis close plus 2 ATR and TP2 at the close plus 3.8 ATR (ATR {price(atr)}). These are volatility-based objectives, not observed liquidity pools.'
    if idea.get('market_regime') == 'RANGE_BOUND':
        for support in record.get('support_zones', []):
            for resistance in record.get('resistance_zones', []):
                midpoint = support['upper']+(resistance['lower']-support['upper'])*.5
                if abs((first or 0)-round(midpoint,6)) <= .00000051 and abs((second or 0)-round(resistance['lower'],6)) <= .00000051:
                    return 'TP1 is the midpoint between the detected range boundaries; TP2 is the lower boundary of detected resistance.'
    match = re.search(r'Target basis: ([^.]+)\.', idea.get('reason', ''))
    if match and idea.get('setup_family') == 'bounce_long':
        return f"The engine selected the nearest eligible overhead {match[1]} target. This strategy uses the same objective for TP1 and TP2."
    return 'The engine supplied these target prices, but its calculation basis was not retained in this analysis. No resistance or liquidity target is inferred.'


def thesis(idea, record):
    calculated = levels(idea)
    timeframe, symbol = record['timeframe'].upper(), record['symbol']
    reason = idea.get('reason') or 'The strategy did not retain a trigger explanation.'
    stop_anchor = re.search(r'Stop anchor swing level:\s*([0-9.eE+-]+)',reason)
    atr_stop = re.search(r'Stop distance:\s*([0-9.]+) ATR (above|below) entry',reason)
    stop_reason = (f"The engine anchored the stop to the recorded swing at {price(float(stop_anchor[1].rstrip('.')))}; the stop level includes the strategy's protective buffer."
        if stop_anchor else f'The recorded stop distance is {atr_stop[1]} ATR {atr_stop[2]} entry.' if atr_stop
        else 'The engine supplied a stop price, but did not retain its structural calculation basis.')
    confirmation = idea.get('entry_quality_reason') or 'Entry confirmation detail was not retained.'
    status = 'confirmed' if idea.get('strategy_decision') == 'TRADE' and idea.get('entry_status') == 'READY' and calculated else 'developing' if idea.get('strategy_decision') == 'WAIT_FOR_RETEST' and idea.get('entry_status') == 'WAIT_FOR_RETEST' else 'not_approved'
    risks = list(idea.get('downgraded_reasons') or [])
    if idea.get('trend_alignment') == 'counter-trend':
        risks.append('The engine identifies this as a counter-trend setup; the broader trend can oppose the proposed move.')
    if idea.get('higher_timeframe_bias') == 'HTF_BEARISH':
        risks.append('The higher-timeframe bias is bearish, opposing a spot long.')
    if idea.get('exhaustion_risk') in ('Medium','High'):
        risks.append(f"Recorded exhaustion risk is {idea['exhaustion_risk'].lower()}.")
    if not risks:
        risks.append('No additional conflict was recorded by the strategy. This does not establish the absence of market, liquidity or execution risk.')
    observed = list(idea.get('reversal_confirmations') or [])
    observed += [sentence.strip()+'.' for sentence in reason.split('. ') if 'Volume supported' in sentence or 'momentum continues' in sentence]
    if not observed:
        observed = ['No separate confirmation list was retained; the recorded trigger above is the available evidence.']
    entry = calculated['entry_zone'] if calculated else idea.get('entry_zone') or []
    entry_text = f"The engine's {timeframe} entry zone is {price(entry[0])}–{price(entry[1])}. " if len(entry) == 2 else 'Valid entry levels are unavailable. '
    intersections = [z for z in record.get('support_zones', []) if len(entry)==2 and z['lower'] <= entry[1] and z['upper'] >= entry[0]]
    if intersections:
        zone = intersections[0]
        entry_text += f"It overlaps detected support at {price(zone['lower'])}–{price(zone['upper'])}. "
    entry_text += confirmation
    bounce = re.search(r'higher low at ([0-9.eE+-]+) and closed above the ([0-9.eE+-]+) bounce high',reason)
    if idea.get('setup_family') == 'bounce_long' and bounce and len(entry)==2 and entry[0]==entry[1] and abs(entry[0]-round((float(bounce[1])+float(bounce[2]))/2,6)) <= .00000051:
        entry_text += f' The limit entry is the midpoint between the recorded higher low at {price(float(bounce[1]))} and bounce high at {price(float(bounce[2]))}.'
    if status == 'developing':
        entry_text += ' A later executable retest is still required; these levels are a developing condition, not an approved entry.'
    current = number(record.get('current_price'))
    if current is not None and len(entry)==2 and current > entry[1]:
        entry_text += ' The analysis close is above the entry zone; confirmation does not justify chasing price outside it.'
    elif current is not None and len(entry)==2 and current < entry[0]:
        entry_text += ' The analysis close is below the entry zone. Recorded confirmation does not authorize a new entry outside that zone.'
    targets = target_basis(idea,record)
    if calculated:
        targets += f" TP1 {price(calculated['take_profit_1'])} offers {calculated['rr1']:.1f}R; TP2 {price(calculated['take_profit_2'])} offers {calculated['rr2']:.1f}R, measured from the entry midpoint before costs."
    invalidation = idea.get('invalid_condition') or 'A separate technical invalidation condition was not retained.'
    invalidation += ' A stop touch and a candle-close invalidation are different events. A later loss of asset qualification or stale data also cancels eligibility for a new entry.'
    return {'status':status, 'levels':calculated, 'strategy_version':idea.get('strategy_version'),
        'setup_type':human(idea.get('setup_family')), 'entry_status':idea.get('entry_status'),
        'sections':[
            {'title':'Market context','text':f"{symbol} on {timeframe}: {human(record.get('market_regime'))}. Higher-timeframe bias: {human(record.get('higher_timeframe_bias'))}. "+(description(idea.get('regime_explanation')) or description(record.get('structure')) or 'The trigger observations below provide the available detail on price structure.')},
            {'title':'Why this trade?','text':reason},
            {'title':'Why this direction?','text':f"The engine identified a spot-long candidate, with {human(idea.get('trend_alignment')).lower()} alignment. "+(description(idea.get('regime_structure')) or description(record.get('structure')) or 'The directional evidence is the recorded price trigger and confirmations below.')+' Bearish market observations do not authorize short selling in Sentinel.'},
            {'title':'Entry reasoning','text':entry_text},
            {'title':'Stop-loss reasoning','text':stop_reason+' '+(f"The recorded stop is {price(idea.get('stop_loss'))}." if calculated else 'Valid stop geometry cannot be confirmed.')},
            {'title':'Target reasoning','text':targets},
            {'title':'Supporting evidence','items':list(dict.fromkeys(observed))},
            {'title':'Conflicting evidence and risks','items':list(dict.fromkeys(risks))},
            {'title':'Invalidation','text':invalidation},
            {'title':'Analyst conclusion','text':f"{symbol}'s {timeframe} {human(idea.get('setup_family')).lower()} is "+('confirmed by the existing strategy and entry gates. The stated entry zone and invalidation remain binding.' if status=='confirmed' else 'awaiting an executable retest; no confirmed entry exists.' if status=='developing' else 'not approved for an entry by the existing strategy gates.')+' The principal recorded risk is: '+risks[0]},
        ]}


def analysis_record(result, asset, timeframe, dataframe):
    """Retain the existing observations, including non-actionable decisions."""
    record = {'schema_version':EXPLANATION_VERSION, 'symbol':asset.get('symbol') or asset['mint'],
        'mint':asset['mint'], 'timeframe':timeframe, 'analyzed_at':asset['updated_at'],
        'market_data_at':str(dataframe.timestamp.iloc[-1]), 'current_price':getattr(result,'current_price',None),
        'market_regime':result.market_condition, 'higher_timeframe_bias':result.higher_timeframe_bias,
        'support_zones':[dump(z) for z in getattr(result,'support_zones',[])],
        'resistance_zones':[dump(z) for z in getattr(result,'resistance_zones',[])],
        'liquidity_sweeps':[dump(s) for s in getattr(result,'liquidity_sweeps',[])],
        'structure':description(getattr(getattr(result,'market_regime_data',None),'structure',None)),
        'no_trade_reason':result.no_trade_reason,
        'rejections':[{'direction':getattr(r,'direction',None),'reason':getattr(r,'reason',None)} for r in getattr(result,'rejected_signals',[])],
        'candidates':[]}
    record['_dataframe'] = dataframe
    for candidate in result.trade_ideas:
        idea = dump(candidate)
        if str(idea.get('direction',getattr(candidate,'direction',''))).lower() != 'long':
            continue
        record['candidates'].append({'idea':idea, 'thesis':thesis(idea,record)})
    record.pop('_dataframe')
    record['analysis_version'] = hashlib.sha256(json.dumps(record,sort_keys=True,default=str).encode()).hexdigest()[:24]
    return record


def asset_intelligence(asset):
    """Fail closed on every read, even if a stored thesis was once confirmed."""
    qualified = asset.get('qualified') is True and not asset.get('stale') and asset.get('state') in ('ESTABLISHED','EMERGING')
    frames = []
    for timeframe in ('1h','4h'):
        analysis = next((a for a in asset.get('analysis',[]) if a.get('timeframe')==timeframe),{})
        evidence = analysis.get('research')
        if not qualified:
            frames.append({'timeframe':timeframe,'status':'not_evaluated','title':'Why no trade?',
                'summary':'Fresh market data is required before technical analysis can be confirmed.' if asset.get('stale') else 'This asset has not completed qualification. Technical scanning has not approved an opportunity; Watchlist status does not imply bearish direction.',
                'requirements':asset.get('qualification_reasons',[]), 'candidates':[]})
        elif not evidence or evidence.get('schema_version') != EXPLANATION_VERSION or evidence.get('mint') != asset.get('mint') or evidence.get('analyzed_at') != asset.get('updated_at') or evidence.get('timeframe') != timeframe:
            frames.append({'timeframe':timeframe,'status':'unavailable','title':'Why no trade?',
                'summary':'Structured technical evidence is unavailable for this analysis. A fresh strategy evaluation is required before a research thesis can be confirmed.',
                'requirements':[], 'candidates':[]})
        else:
            candidates = []
            for candidate in evidence.get('candidates',[]):
                idea, note = candidate.get('idea',{}), candidate.get('thesis',{})
                if str(idea.get('direction')).lower() != 'long':
                    continue
                if note.get('status') == 'confirmed' and not any(
                    str(op.get('direction')).lower() == 'long' and op.get('strategy_decision') == 'TRADE' and op.get('entry_status') == 'READY'
                    and all(op.get(key)==idea.get(key) for key in ('entry_zone','stop_loss','take_profit_1','take_profit_2'))
                    for op in analysis.get('opportunities',[])):
                    continue
                if note.get('levels') != levels(idea):
                    continue
                candidates.append(candidate)
            ready = any(c['thesis']['status']=='confirmed' for c in candidates)
            developing = any(c['thesis']['status']=='developing' for c in candidates)
            reasons = [r['reason'] for r in evidence.get('rejections',[]) if r.get('reason') and str(r.get('direction')).lower() == 'long']
            summary = evidence.get('no_trade_reason') or (reasons[0] if reasons else 'The strategy did not approve a spot-long opportunity. A complete entry trigger and existing strategy gates must pass on a subsequent evaluation.')
            frames.append(evidence | {'candidates':candidates, 'status':'confirmed' if ready else 'developing' if developing else 'no_trade',
                'title':'Trade Thesis' if ready else 'Developing setup' if developing else 'Why no trade?',
                'summary':summary, 'requirements':reasons})
    return {'explanation_version':EXPLANATION_VERSION,'qualification_status':'qualified' if qualified else 'stale' if asset.get('stale') else 'not_qualified', 'frames':frames}
