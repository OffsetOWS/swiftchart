const app = document.querySelector('#app');

const variants = [
  { name: 'Signal First', className: 'variant-signal', axis: 'The next decision leads' },
  { name: 'Market Brief', className: 'variant-brief', axis: 'Context and regime lead' },
  { name: 'Command Deck', className: 'variant-command', axis: 'Compact scan density leads' },
];

const signals = [
  { id: 'btc', symbol: 'BTCUSDT', direction: 'LONG', timeframe: '4H', score: 92, entry: '116,240–116,680', current: '116,510', stop: '114,720', tp1: '119,340', tp2: '122,180', rr: '3.1R', bias: 'Bullish', status: 'Retest ready', age: '18m' },
  { id: 'eth', symbol: 'ETHUSDT', direction: 'LONG', timeframe: '4H', score: 88, entry: '3,782–3,806', current: '3,799', stop: '3,712', tp1: '3,914', tp2: '4,028', rr: '2.8R', bias: 'Bullish', status: 'At entry', age: '42m' },
  { id: 'aud', symbol: 'AUDUSD', direction: 'SHORT', timeframe: '1H', score: 86, entry: '0.64820–0.64870', current: '0.64842', stop: '0.65015', tp1: '0.64560', tp2: '0.64320', rr: '3.4R', bias: 'Bearish', status: 'Fresh', age: '9m' },
  { id: 'xau', symbol: 'XAUUSD', direction: 'LONG', timeframe: '1H', score: 81, entry: '2,418.6–2,421.2', current: '2,424.8', stop: '2,407.4', tp1: '2,438.0', tp2: '2,452.6', rr: '2.5R', bias: 'Bullish', status: 'TP1 near', age: '1h 12m' },
];

const activeTrades = [
  { symbol: 'XAUUSD', direction: 'LONG', timeframe: '1H', state: 'Approaching TP1', r: '+0.8R', age: '1h 12m', progress: 74 },
  { symbol: 'ETHUSDT', direction: 'LONG', timeframe: '4H', state: 'TP1 hit · TP2 running', r: '+1.4R', age: '5h 28m', progress: 82 },
  { symbol: 'AUDUSD', direction: 'SHORT', timeframe: '1H', state: 'Waiting at entry', r: '0.0R', age: '42m', progress: 22 },
  { symbol: 'USDJPY', direction: 'SHORT', timeframe: '4H', state: 'Approaching stop', r: '-0.6R', age: '11h', progress: 68, danger: true },
  { symbol: 'SOLUSDT', direction: 'LONG', timeframe: '6H', state: 'Stale · review', r: '+0.1R', age: '19h', progress: 41 },
];

const completed = [
  { symbol: 'EURUSD', direction: 'LONG', timeframe: '4H', outcome: 'TP2', r: '+3.2R', time: 'Today · 08:42' },
  { symbol: 'BTCUSDT', direction: 'LONG', timeframe: '4H', outcome: 'Partial win', r: '+1.1R', time: 'Yesterday · 21:16' },
  { symbol: 'USDJPY', direction: 'SHORT', timeframe: '1H', outcome: 'Breakeven', r: '0.0R', time: 'Yesterday · 14:05' },
  { symbol: 'ETHUSDT', direction: 'SHORT', timeframe: '6H', outcome: 'Loss', r: '-1.0R', time: 'Aug 7 · 18:20' },
  { symbol: 'XAUUSD', direction: 'LONG', timeframe: '1H', outcome: 'TP1', r: '+1.6R', time: 'Aug 7 · 09:31' },
];

const wins = [
  { symbol: 'EURUSD', direction: 'LONG', timeframe: '4H', outcome: 'TP2', r: '+3.2R', time: '2h ago' },
  { symbol: 'SOLUSDT', direction: 'LONG', timeframe: '6H', outcome: 'TP1 + trail', r: '+2.1R', time: '8h ago' },
  { symbol: 'AUDUSD', direction: 'SHORT', timeframe: '1H', outcome: 'TP2', r: '+3.4R', time: 'Yesterday' },
];

const notifications = [
  { kind: 'signal', title: 'New high-conviction signal', body: 'BTCUSDT LONG · 4H · score 92', time: '4m' },
  { kind: 'entry', title: 'Entry reached', body: 'AUDUSD is inside the 0.64820–0.64870 entry zone.', time: '18m' },
  { kind: 'tp', title: 'TP1 hit', body: 'ETHUSDT secured +1.4R. TP2 remains active.', time: '1h' },
  { kind: 'retest', title: 'Retest ready', body: 'BTCUSDT structure has confirmed at the entry zone.', time: '2h' },
  { kind: 'sl', title: 'Stop reached', body: 'USDJPY closed at -1.0R. Risk was contained.', time: 'Yesterday' },
];

const icons = {
  bell: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"/><path d="M10 21h4"/></svg>',
  home: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="m3 11 9-8 9 8"/><path d="M5 10v10h14V10M9 20v-6h6v6"/></svg>',
  scan: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M4 8V4h4M16 4h4v4M20 16v4h-4M8 20H4v-4"/><path d="M8 12h8"/></svg>',
  trades: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M5 19V9m7 10V5m7 14v-7"/><path d="m3 12 4-4 4 3 6-7 4 3"/></svg>',
  history: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 2"/></svg>',
  user: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>',
  search: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></svg>',
  arrow: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="m15 18-6-6 6-6"/></svg>',
  radar: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="12" cy="12" r="8"/><path d="M12 4v8l5 3M4 12h2M18 12h2"/></svg>',
  check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="m5 12 4 4L19 6"/></svg>',
  trend: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="m3 17 6-6 4 4 8-9"/><path d="M15 6h6v6"/></svg>',
  tune: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M4 7h10M18 7h2M4 17h3M11 17h9"/><circle cx="16" cy="7" r="2"/><circle cx="9" cy="17" r="2"/></svg>',
  moon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M20 15a8 8 0 0 1-11-11 8 8 0 1 0 11 11"/></svg>',
  shield: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M12 22s8-4 8-11V5l-8-3-8 3v6c0 7 8 11 8 11"/></svg>',
  help: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="12" cy="12" r="9"/><path d="M9.8 9a2.3 2.3 0 0 1 4.4 1c0 1.5-2.2 1.7-2.2 3M12 17h.01"/></svg>',
  logout: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M10 17l5-5-5-5M15 12H3M15 4h5v16h-5"/></svg>',
  close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="m6 6 12 12M18 6 6 18"/></svg>',
};

const state = {
  variant: Math.max(0, Math.min(2, (Number(new URLSearchParams(location.search).get('v')) || 1) - 1)),
  screen: new URLSearchParams(location.search).get('screen') || 'home',
  market: 'Crypto',
  timeframe: '4H',
  scanState: new URLSearchParams(location.search).get('state') || 'idle',
  scanProgress: 0,
  tradeTab: 'active',
  toast: null,
  sheet: null,
  detail: signals[0],
  historyMarket: 'All',
  notificationsEnabled: true,
  replayKey: 0,
  pickerHidden: new URLSearchParams(location.search).get('picker') === '0',
  authState: 'idle',
};

let scanTimer = null;
let toastTimer = null;

function esc(value) {
  return String(value).replace(/[&<>'"]/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
}

function directionTag(direction) {
  return `<span class="direction ${direction === 'SHORT' ? 'short' : ''}">${direction}</span>`;
}

function setUrl() {
  const url = new URL(location.href);
  url.searchParams.set('v', state.variant + 1);
  url.searchParams.set('screen', state.screen);
  if (state.screen === 'scan') url.searchParams.set('state', state.scanState);
  else url.searchParams.delete('state');
  history.replaceState(null, '', url);
}

function topbar() {
  if (state.screen === 'auth') return `<header class="topbar"><div class="brand"><div class="brand-mark">S</div><div class="brand-copy"><strong>SWIFTCHART</strong><span>vNext prototype</span></div></div><button class="icon-button" data-action="go-account" aria-label="Close authentication preview">${icons.close}</button></header>`;
  return `<header class="topbar">
    <div class="brand"><div class="brand-mark">S</div><div class="brand-copy"><strong>SWIFTCHART</strong><span>${variants[state.variant].axis}</span></div></div>
    <div class="top-actions"><button class="icon-button" data-action="notifications" aria-label="Open notifications">${icons.bell}<span class="unread-dot"></span></button></div>
  </header>`;
}

function marketSwitch() {
  return `<div class="market-rail"><div class="market-status"><span class="status-dot"></span><span>${state.market === 'Crypto' ? 'Crypto liquid · volatility moderate' : 'London open · USD mixed'}</span></div><div class="segmented" aria-label="Market"><button data-market="Crypto" aria-selected="${state.market === 'Crypto'}">Crypto</button><button data-market="Forex" aria-selected="${state.market === 'Forex'}">Forex</button></div></div>`;
}

function signalRow(signal) {
  const short = signal.direction === 'SHORT';
  return `<button class="signal-row ${short ? 'short' : ''}" data-signal="${signal.id}">
    <span class="row-main"><span class="row-title">${esc(signal.symbol)} ${directionTag(signal.direction)}</span><span class="row-sub"><span>${signal.timeframe}</span><span>${signal.status}</span><span>${signal.age}</span></span></span>
    <span class="row-value"><strong>${signal.score}</strong><span>${signal.rr}</span></span>
  </button>`;
}

function performanceStrip() {
  return `<div class="performance-strip"><div class="stat"><strong class="tone-long">+7.6R</strong><span>30-day result</span></div><div class="stat"><strong>64%</strong><span>TP1 reached</span></div><div class="stat"><strong>11</strong><span>tracked calls</span></div></div>`;
}

function winsBlock(full = false) {
  return `<div>${wins.slice(0, full ? wins.length : 2).map(win => `<div class="recent-win"><div><strong>${win.symbol} ${directionTag(win.direction)}</strong><p>${win.timeframe} · ${win.outcome}</p></div><div class="win-result"><strong>${win.r}</strong><span>${win.time}</span></div></div>`).join('')}</div>`;
}

function homeScreen() {
  const opportunitySection = `<section class="section"><div class="section-head"><h2>Latest opportunities</h2><button class="text-button" data-action="go-scan">Scan market</button></div><div class="signal-list">${signals.slice(0, 3).map(signalRow).join('')}</div></section>`;
  const activeSection = `<section class="section"><div class="section-head"><h2>Active signals</h2><button class="text-button" data-action="go-trades">View all</button></div>${tradeRow(activeTrades[0])}${tradeRow(activeTrades[1])}</section>`;
  const winsSection = `<section class="section"><div class="section-head"><div><h2>Recent wins</h2><p>Verified calls you missed</p></div><button class="text-button" data-action="recent-wins">See all</button></div>${winsBlock()}</section>`;
  const decision = `<section class="decision-panel"><div class="decision-top"><div><span class="eyebrow">${state.market} market brief</span><h1>${state.market === 'Crypto' ? 'Bullish, but selective.' : 'USD mixed. Wait for London structure.'}</h1><p>${state.market === 'Crypto' ? 'BTC leads while mid-caps remain uneven. Two retest setups deserve attention.' : 'AUDUSD has the cleanest bearish continuation after liquidity sweep.'}</p></div><div><div class="market-score">${state.market === 'Crypto' ? '78' : '71'}</div><div class="score-label">market<br>quality</div></div></div><div class="decision-meta"><span>Best setup <strong>${state.market === 'Crypto' ? 'BTCUSDT' : 'AUDUSD'}</strong></span><span>Active <strong>${state.market === 'Crypto' ? '4' : '2'}</strong></span><span>Risk <strong>Normal</strong></span></div><button class="button scan-cta" data-action="go-scan"><span>Scan ${state.market} now</span><span>→</span></button></section>`;

  const ordered = state.variant === 1
    ? `${decision}${performanceStrip()}${activeSection}${opportunitySection}${winsSection}`
    : state.variant === 2
      ? `${performanceStrip()}${opportunitySection}${activeSection}${winsSection}`
      : `${decision}${opportunitySection}${activeSection}${performanceStrip()}${winsSection}`;

  return `<main class="page page-enter"><div><span class="eyebrow">Monday, 10 August</span><h1 class="page-title">Your market, in focus.</h1><p class="page-subtitle">Only the setups that clear SwiftChart's structure and risk filters.</p></div>${marketSwitch()}${ordered}</main>`;
}

function scanResult() {
  const map = {
    trade: { label: 'TRADE', title: 'BTCUSDT', meta: 'LONG · 4H · 3.1R', cls: '', copy: 'Structure held after a liquidity sweep. Entry is active with room to TP1.', action: '<button class="button full" data-signal="btc">Open signal</button>' },
    wait: { label: 'WAIT FOR RETEST', title: 'AUDUSD', meta: 'SHORT · 1H · score 84', cls: 'wait', copy: 'Bias is valid, but price has not retested the 0.64820–0.64870 entry zone.', action: '<button class="button secondary full" data-action="notify-retest">Notify me at retest</button>' },
    no_trade: { label: 'NO TRADE', title: 'ETHUSDT', meta: '4H · score 61', cls: 'quiet', copy: 'Reward-to-risk is compressed and market structure is not clean enough.', action: '<button class="button secondary full" data-action="reset-scan">Adjust scan</button>' },
    error: { label: 'SCAN ERROR', title: 'Market data unavailable', meta: 'No trading decision was generated', cls: 'error', copy: 'The latest candles could not be verified. Your previous results remain available.', action: '<button class="button secondary full" data-action="run-scan">Try again</button>' },
    cached: { label: 'CACHED RESULT', title: 'BTCUSDT', meta: 'LONG · 4H · generated 7m ago', cls: '', copy: 'Live refresh is delayed. This setup is shown from the last verified market snapshot.', action: '<button class="button full" data-signal="btc">Review cached signal</button>' },
  };
  const data = map[state.scanState] || map.trade;
  return `<div class="scan-result"><div class="result-head"><div><span class="eyebrow tone-${data.cls === 'error' ? 'short' : data.cls || 'long'}">${data.label}</span><div class="result-symbol">${data.title}</div><div class="result-meta">${data.meta}</div></div>${['trade','cached','wait'].includes(state.scanState) ? '<div class="score-disc">92</div>' : ''}</div><div class="result-callout ${data.cls}">${data.copy}</div>${state.scanState === 'cached' ? '<span class="cached">◷ Using verified snapshot · auto-refresh pending</span>' : ''}<div style="margin-top:16px">${data.action}</div></div>`;
}

function scanStage() {
  if (state.scanState === 'scanning') return `<section class="scan-stage"><div class="scan-glyph">${icons.radar}</div><h2>Reading market structure</h2><p>Checking trend, liquidity, entry quality, and reward-to-risk.</p><div class="progress-line" style="--progress:${state.scanProgress}%"><span></span></div><div class="scan-steps"><span>${state.scanProgress < 38 ? 'Fetching candles' : state.scanProgress < 72 ? 'Validating structure' : 'Ranking setup'}</span><span>${state.scanProgress}%</span></div></section>`;
  if (state.scanState === 'idle') return `<section class="scan-stage scan-stage-idle"><div class="scan-glyph">${icons.radar}</div><h2>Ready to scan</h2><p>Choose a market and timeframe. SwiftChart will return a trade, a wait condition, or no trade.</p></section>`;
  return `<section class="scan-stage">${scanResult()}</section>`;
}

function scanScreen() {
  return `<main class="page page-enter"><span class="eyebrow">Decision engine</span><h1 class="page-title">Scan the market.</h1><p class="page-subtitle">One clear outcome. No forced setups.</p>${marketSwitch()}<section class="scan-controls"><div class="control-group"><label class="control-label"><span>Instrument</span><span>Optional</span></label><div class="input-wrap">${icons.search}<input class="input" aria-label="Instrument" placeholder="BTCUSDT, EURUSD, XAUUSD" /></div></div><div class="control-group"><div class="control-label"><span>Timeframe</span><span>Structure + execution</span></div><div class="choice-row">${['1H','4H','6H','1D'].map(tf => `<button class="choice" data-timeframe="${tf}" aria-pressed="${state.timeframe === tf}">${tf}</button>`).join('')}</div></div><button class="button scan-cta" data-action="run-scan" ${state.scanState === 'scanning' ? 'disabled' : ''}><span>${state.scanState === 'scanning' ? 'Scanning…' : `Scan ${state.market}`}</span><kbd>ENTER</kbd><span>→</span></button></section>${scanStage()}<section class="section"><div class="section-head"><h2>Preview states</h2><p>Prototype controls</p></div><div class="filter-rail" style="margin-top:0">${['trade','wait','no_trade','error','cached'].map(s => `<button class="filter-chip" data-scan-state="${s}" aria-pressed="${state.scanState === s}">${s.replace('_',' ')}</button>`).join('')}</div></section></main>`;
}

function detailScreen() {
  const s = state.detail;
  return `<main class="page page-enter"><div class="detail-header"><button class="back-button" data-action="detail-back">${icons.arrow} Back</button><div class="detail-title"><div><div>${directionTag(s.direction)} <span class="eyebrow" style="margin-left:6px">${s.timeframe}</span></div><h1>${s.symbol}</h1><p>${s.bias} structure · ${s.status}</p></div><div class="score-disc">${s.score}</div></div></div><div class="metric-grid"><div class="metric"><span>Current R</span><strong class="tone-long">+0.4R</strong></div><div class="metric"><span>Setup R:R</span><strong>${s.rr}</strong></div><div class="metric"><span>Age</span><strong>${s.age}</strong></div></div><section class="section"><div class="section-head"><h2>Price plan</h2><p>Risk defined</p></div><div class="ladder" style="--current:55%"><div class="ladder-track"></div><div class="ladder-current"></div><div class="price-level tp"><span>TP2 · full target</span><strong>${s.tp2}</strong></div><div class="price-level tp"><span>TP1 · protect trade</span><strong>${s.tp1}</strong></div><div class="price-level current"><span>Current price</span><strong>${s.current}</strong></div><div class="price-level"><span>Entry zone</span><strong>${s.entry}</strong></div><div class="price-level sl"><span>Stop · invalidation</span><strong>${s.stop}</strong></div></div></section><section class="section"><div class="section-head"><h2>Why this setup</h2><p>3 confirmations</p></div><p class="reasoning"><strong>Trend aligned.</strong> Price reclaimed the 4H range after sweeping sell-side liquidity. The retest held above displacement, while the stop remains beyond structural invalidation—not an arbitrary percentage.</p></section><div class="sticky-actions"><button class="button secondary" data-action="save-signal">Save</button><button class="button" data-action="take-trade">Take trade</button></div></main>`;
}

function tradeRow(trade) {
  const short = trade.direction === 'SHORT';
  const danger = trade.danger;
  return `<button class="signal-row ${short ? 'short' : ''}" data-action="open-trade"><span class="row-main"><span class="row-title">${trade.symbol} ${directionTag(trade.direction)}</span><span class="row-sub"><span>${trade.timeframe}</span><span>${trade.age}</span><span class="${danger ? 'tone-short' : ''}">${trade.r}</span></span></span><span class="trade-progress ${danger ? 'danger' : ''}"><span class="row-value"><strong>${trade.r}</strong></span><span class="trade-progress-bar" style="--p:${trade.progress}%"><span></span></span><span class="state-label">${trade.state}</span></span></button>`;
}

function completedRow(trade) {
  const loss = trade.outcome === 'Loss';
  return `<button class="signal-row ${trade.direction === 'SHORT' ? 'short' : ''}" data-action="open-trade"><span class="row-main"><span class="row-title">${trade.symbol} ${directionTag(trade.direction)}</span><span class="row-sub"><span>${trade.timeframe}</span><span>${trade.time}</span><span>${trade.outcome}</span></span></span><span class="row-value"><strong class="${loss ? 'tone-short' : trade.r === '0.0R' ? 'tone-quiet' : 'tone-long'}">${trade.r}</strong><span>${trade.outcome}</span></span></button>`;
}

function tradesScreen() {
  return `<main class="page page-enter"><span class="eyebrow">Tracked setups</span><h1 class="page-title">Trades</h1><p class="page-subtitle">Know what needs attention without opening every signal.</p><div class="tabs"><button data-trade-tab="active" aria-selected="${state.tradeTab === 'active'}">Active · 5</button><button data-trade-tab="completed" aria-selected="${state.tradeTab === 'completed'}">Completed</button></div>${state.tradeTab === 'active' ? `<div class="signal-list">${activeTrades.map(tradeRow).join('')}</div><section class="section"><div class="empty-state" style="min-height:140px"><h2>Nothing else needs action</h2><p>SwiftChart will surface entry, TP, stop, and stale-trade changes here.</p></div></section>` : `<div class="signal-list">${completed.map(completedRow).join('')}</div>`}</main>`;
}

function historyScreen() {
  const filtered = state.historyMarket === 'All' ? completed : completed.filter(t => state.historyMarket === 'Crypto' ? t.symbol.endsWith('USDT') : !t.symbol.endsWith('USDT'));
  return `<main class="page page-enter"><span class="eyebrow">Performance record</span><h1 class="page-title">History</h1><p class="page-subtitle">Browse outcomes without turning every win or loss into a billboard.</p><div class="history-summary"><div><strong>+7.6R</strong><span>Last 30 days · 11 completed</span></div><button class="icon-button" data-action="filters" aria-label="Open filters">${icons.tune}</button></div><div class="filter-rail">${['All','Crypto','Forex'].map(m => `<button class="filter-chip" data-history-market="${m}" aria-pressed="${state.historyMarket === m}">${m}</button>`).join('')}<button class="filter-chip" data-action="filters">4H</button><button class="filter-chip" data-action="filters">Outcome</button><button class="filter-chip" data-action="filters">30 days</button></div><div class="signal-list">${filtered.length ? filtered.map(completedRow).join('') : `<div class="empty-state">${icons.history}<h2>No Forex outcomes yet</h2><p>Completed Forex trades will appear when they match the selected period.</p><button class="button secondary" data-history-market="All" style="margin-top:16px">Clear filter</button></div>`}</div></main>`;
}

function recentWinsScreen() {
  return `<main class="page page-enter"><button class="back-button" data-action="go-home">${icons.arrow} Home</button><span class="eyebrow" style="display:block;margin-top:12px">Verified social proof</span><h1 class="page-title">Recent wins</h1><p class="page-subtitle">Calls published before the move—shown calmly, with the original risk attached.</p><section class="section">${winsBlock(true)}</section><div class="result-callout quiet" style="margin-top:24px">Outcomes are historical and not a promise of future performance. Every call included a defined stop before entry.</div></main>`;
}

function notificationsScreen() {
  return `<main class="page page-enter"><span class="eyebrow">Grouped by event</span><h1 class="page-title">Notifications</h1><p class="page-subtitle">Only changes that affect a trading decision.</p><div class="date-label">Today</div><div class="notification-list">${notifications.slice(0,4).map(notificationRow).join('')}</div><div class="date-label">Earlier</div><div class="notification-list">${notifications.slice(4).map(notificationRow).join('')}</div></main>`;
}

function notificationRow(note) {
  return `<button class="notification-row" data-action="open-notification"><span class="notification-icon">${note.kind === 'tp' ? icons.check : note.kind === 'sl' ? icons.trend : icons.bell}</span><span class="notification-copy"><strong>${note.title}</strong><p>${note.body}</p></span><span class="notification-time">${note.time}</span></button>`;
}

function accountScreen() {
  return `<main class="page page-enter"><span class="eyebrow">Personal settings</span><h1 class="page-title">Account</h1><div class="profile"><div class="avatar">DO</div><div><strong>doflam</strong><p>SwiftChart Pro · Lagos time</p></div></div><section class="section"><div class="section-head"><h2>Preferences</h2></div><div class="settings-list"><button class="setting-row" data-action="toggle-notifications">${icons.bell}<strong>Trade notifications</strong><span class="toggle ${state.notificationsEnabled ? 'on' : ''}"></span></button><button class="setting-row" data-action="appearance">${icons.moon}<strong>Appearance</strong><span>Dark <b class="chevron">›</b></span></button><button class="setting-row" data-action="trading-settings">${icons.tune}<strong>Trading settings</strong><span>Standard risk <b class="chevron">›</b></span></button></div></section><section class="section"><div class="section-head"><h2>Account</h2></div><div class="settings-list"><button class="setting-row" data-action="support">${icons.help}<strong>Support</strong><span class="chevron">›</span></button><button class="setting-row" data-action="security">${icons.shield}<strong>Security</strong><span class="chevron">›</span></button><button class="setting-row" data-action="preview-auth">${icons.logout}<strong>Preview authentication</strong><span class="chevron">›</span></button><button class="setting-row" data-action="logout-mock">${icons.logout}<strong class="tone-short">Log out</strong><span></span></button></div></section></main>`;
}

function authScreen() {
  return `<main class="page page-enter auth-page"><div class="auth-mark">S</div><span class="eyebrow">Welcome back</span><h1>Sign in to SwiftChart.</h1><p>Continue where your market left off.</p><form class="auth-form" data-action="auth-submit"><label class="auth-label">Email<input class="auth-input" type="email" value="you@example.com" autocomplete="email" /></label><label class="auth-label">Password<input class="auth-input" type="password" placeholder="Your password" autocomplete="current-password" /></label><button class="text-button" type="button" data-action="forgot" style="float:right;margin:6px 0 10px">Forgot password?</button>${state.authState === 'error' ? '<div class="result-callout error" style="clear:both;margin:8px 0 12px">We could not verify this account. Check your details or reset your password.</div>' : ''}<button class="button full" type="submit" ${state.authState === 'loading' ? 'disabled' : ''}>${state.authState === 'loading' ? 'Restoring session…' : 'Sign in'}</button><div class="auth-divider">or</div><button class="button ghost full" type="button" data-action="google" ${state.authState === 'loading' ? 'disabled' : ''}>Continue with Google</button></form><p class="auth-note">Prototype only. Authentication is disabled and no credentials leave this page.</p></main>`;
}

function nav() {
  if (state.screen === 'auth' || state.screen === 'detail' || state.screen === 'recent-wins') return '';
  const items = [ ['home','home','Home'], ['scan','scan','Scan'], ['trades','trades','Trades'], ['history','history','History'], ['account','user','Account'] ];
  return `<nav class="bottom-nav" aria-label="Primary">${items.map(([screen, icon, label]) => `<button class="nav-item" data-screen="${screen}" ${state.screen === screen ? 'aria-current="page"' : ''}>${icons[icon]}<span>${label}</span></button>`).join('')}</nav>`;
}

function picker() {
  if (state.pickerHidden) return '';
  return `<nav class="proto-picker" aria-label="Prototype variants"><span class="proto-picker-highlight" aria-hidden="true"></span>${variants.map((variant, i) => `<button class="proto-picker-item" data-variant="${i}" ${state.variant === i ? 'data-active aria-current="true"' : ''}>${variant.name.replace('Market ', '')}</button>`).join('')}<span class="proto-picker-divider" aria-hidden="true"></span><button class="proto-picker-item proto-picker-replay" data-action="replay" aria-label="Replay animation (R)">↻</button></nav>`;
}

function overlay() {
  if (!state.sheet) return '';
  const contents = {
    filters: `<div class="sheet-head"><h2>Filter history</h2><button class="icon-button" data-action="close-sheet">${icons.close}</button></div><div class="control-group"><div class="control-label"><span>Timeframe</span></div><div class="choice-row"><button class="choice" aria-pressed="true">All</button><button class="choice">1H</button><button class="choice">4H</button><button class="choice">6H</button></div></div><div class="control-group"><div class="control-label"><span>Outcome</span></div><div class="choice-row"><button class="choice" aria-pressed="true">All</button><button class="choice">Win</button><button class="choice">Loss</button></div></div><button class="button full" data-action="close-sheet" style="margin-top:20px">Apply filters</button>`,
    take: `<div class="sheet-head"><h2>Prototype trade preview</h2><button class="icon-button" data-action="close-sheet">${icons.close}</button></div><div class="result-callout quiet">No order will be sent. Production execution, balances, and APIs are intentionally disconnected.</div><div class="metric-grid"><div class="metric"><span>Pair</span><strong>${state.detail.symbol}</strong></div><div class="metric"><span>Risk</span><strong>1.0%</strong></div><div class="metric"><span>R:R</span><strong>${state.detail.rr}</strong></div></div><button class="button full" data-action="mock-confirm" style="margin-top:20px">Acknowledge prototype</button>`,
    settings: `<div class="sheet-head"><h2>Trading settings</h2><button class="icon-button" data-action="close-sheet">${icons.close}</button></div><p class="page-subtitle">These controls are mocked and do not change production behavior.</p><div class="settings-list" style="margin-top:16px"><button class="setting-row"><span></span><strong>Default risk</strong><span>1.0%</span></button><button class="setting-row"><span></span><strong>Minimum score</strong><span>80</span></button><button class="setting-row"><span></span><strong>Stale after</strong><span>18 hours</span></button></div>`,
  };
  return `<div class="scrim" data-action="close-sheet"><section class="sheet" role="dialog" aria-modal="true" aria-label="${state.sheet}"><div class="sheet-handle"></div><div data-sheet-content>${contents[state.sheet] || contents.settings}</div></section></div>`;
}

function toast() {
  if (!state.toast) return '';
  return `<div class="toast" role="status"><div class="toast-icon">${icons.check}</div><div><strong>${state.toast.title}</strong><p>${state.toast.body}</p></div><button data-action="close-toast" aria-label="Dismiss">×</button></div>`;
}

function render() {
  clearTimeout(toastTimer);
  const screens = { home: homeScreen, scan: scanScreen, detail: detailScreen, trades: tradesScreen, history: historyScreen, notifications: notificationsScreen, account: accountScreen, auth: authScreen, 'recent-wins': recentWinsScreen };
  app.innerHTML = `<div class="prototype-canvas"><div class="phone ${variants[state.variant].className}" data-replay="${state.replayKey}">${topbar()}${(screens[state.screen] || homeScreen)()}${nav()}</div>${picker()}${overlay()}${toast()}</div>`;
  setUrl();
  requestAnimationFrame(() => requestAnimationFrame(positionPicker));
  if (state.toast) toastTimer = setTimeout(() => { state.toast = null; render(); }, 3600);
}

function positionPicker() {
  const pickerEl = document.querySelector('.proto-picker');
  const active = pickerEl?.querySelector('[data-active]');
  const highlight = pickerEl?.querySelector('.proto-picker-highlight');
  if (!pickerEl || !active || !highlight) return;
  highlight.style.width = `${active.offsetWidth}px`;
  highlight.style.transform = `translateX(${active.offsetLeft}px)`;
  pickerEl.setAttribute('data-ready', '');
}

function showToast(title, body) {
  state.toast = { title, body };
  render();
}

function navigate(screen) {
  state.screen = screen;
  state.sheet = null;
  window.scrollTo(0, 0);
  render();
}

function runScan() {
  clearInterval(scanTimer);
  state.scanState = 'scanning';
  state.scanProgress = 12;
  render();
  scanTimer = setInterval(() => {
    state.scanProgress = Math.min(94, state.scanProgress + (state.scanProgress < 60 ? 17 : 9));
    render();
    if (state.scanProgress >= 94) {
      clearInterval(scanTimer);
      setTimeout(() => { state.scanState = 'trade'; render(); }, 360);
    }
  }, 320);
}

function runAuthPreview() {
  state.authState = 'loading';
  render();
  setTimeout(() => {
    state.authState = 'error';
    render();
  }, 900);
}

document.addEventListener('click', (event) => {
  const target = event.target.closest('button, [data-action]');
  if (!target) return;
  if (target.matches('[data-sheet-content], [data-sheet-content] *')) event.stopPropagation();
  const screen = target.dataset.screen;
  if (screen) return navigate(screen);
  if (target.dataset.variant != null) { state.variant = Number(target.dataset.variant); return render(); }
  if (target.dataset.market) { state.market = target.dataset.market; return render(); }
  if (target.dataset.timeframe) { state.timeframe = target.dataset.timeframe; return render(); }
  if (target.dataset.scanState) { clearInterval(scanTimer); state.scanState = target.dataset.scanState; return render(); }
  if (target.dataset.tradeTab) { state.tradeTab = target.dataset.tradeTab; return render(); }
  if (target.dataset.historyMarket) { state.historyMarket = target.dataset.historyMarket; return render(); }
  if (target.dataset.signal) { state.detail = signals.find(s => s.id === target.dataset.signal) || signals[0]; return navigate('detail'); }

  const action = target.dataset.action;
  if (!action) return;
  const actions = {
    'go-home': () => navigate('home'),
    'go-scan': () => navigate('scan'),
    'go-trades': () => navigate('trades'),
    'go-account': () => navigate('account'),
    'notifications': () => navigate('notifications'),
    'recent-wins': () => navigate('recent-wins'),
    'run-scan': runScan,
    'reset-scan': () => { state.scanState = 'idle'; render(); },
    'notify-retest': () => showToast('Retest alert set', 'You will be notified when AUDUSD reaches the verified zone.'),
    'detail-back': () => navigate('scan'),
    'save-signal': () => showToast('Signal saved', `${state.detail.symbol} is available in your tracked setups.`),
    'take-trade': () => { state.sheet = 'take'; render(); },
    'mock-confirm': () => { state.sheet = null; showToast('Prototype acknowledged', 'No trade or account mutation occurred.'); },
    'filters': () => { state.sheet = 'filters'; render(); },
    'close-sheet': () => { state.sheet = null; render(); },
    'close-toast': () => { state.toast = null; render(); },
    'open-trade': () => { state.detail = signals[3]; navigate('detail'); },
    'open-notification': () => { state.detail = signals[0]; navigate('detail'); },
    'toggle-notifications': () => { state.notificationsEnabled = !state.notificationsEnabled; render(); },
    'appearance': () => showToast('Dark mode is active', 'The prototype is dark-first; light mode is intentionally out of scope.'),
    'trading-settings': () => { state.sheet = 'settings'; render(); },
    'support': () => showToast('Support preview', 'A real implementation would open the existing support flow.'),
    'security': () => showToast('Security preview', 'Authentication and account contracts remain unchanged.'),
    'preview-auth': () => navigate('auth'),
    'logout-mock': () => showToast('Logout is mocked', 'Your production session was not changed.'),
    'forgot': () => showToast('Reset link preview', 'No email was sent from this isolated prototype.'),
    'google': () => showToast('Google sign-in preview', 'OAuth is intentionally disconnected.'),
    'replay': () => { state.replayKey += 1; render(); },
  };
  actions[action]?.();
});

document.addEventListener('submit', (event) => {
  event.preventDefault();
  if (event.target.dataset.action === 'auth-submit') runAuthPreview();
});

document.addEventListener('keydown', (event) => {
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName) || event.target.isContentEditable) return;
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  const num = Number.parseInt(event.key, 10);
  if (num >= 1 && num <= variants.length) { state.variant = num - 1; render(); }
  else if (event.key === 'ArrowRight') { state.variant = (state.variant + 1) % variants.length; render(); }
  else if (event.key === 'ArrowLeft') { state.variant = (state.variant - 1 + variants.length) % variants.length; render(); }
  else if (event.key.toLowerCase() === 'r') { state.replayKey += 1; render(); }
  else if (event.key === 'Enter' && state.screen === 'scan') runScan();
});

window.addEventListener('resize', positionPicker);
window.scrollTo(0, 0);
render();
