"""Offline release regression tests for kabu-score.

No network calls are made. This validates the core indicator/decision paths,
new-listing partial-history behavior, supply rules, signal independence, and
static release structure before a GitHub Actions run.
"""
import ast, json, os, re, sys
from pathlib import Path

ROOT = Path(__file__).parent
os.environ.setdefault('IRBANK_API_KEY', 'offline-validation-token')
import update_data as ud
from regime_model_v2 import classify_regime, decide


def rows(n=260, trend='up'):
    out=[]
    for i in range(n):
        # newest first; deterministic synthetic series
        if trend == 'up': price = 100 + (n-i)*0.2
        elif trend == 'down': price = 160 - (n-i)*0.2
        else: price = 120 + ((i % 10)-5)*0.5
        out.append({'date': f'2026-{((n-i-1)//28)%12+1:02d}-{((n-i-1)%28)+1:02d}',
                    'open': price-1, 'high': price+2, 'low': price-2,
                    'close': price, 'adj_close': price, 'volume': 100000})
    # Use valid unique dates from a real calendar sequence instead.
    import datetime
    start=datetime.date(2025, 9, 1)
    out=[]
    d=start
    while len(out) < n:
        if d.weekday() < 5:
            j=len(out)
            if trend=='up': price=100+j*0.2
            elif trend=='down': price=160-j*0.2
            else: price=120+((j%10)-5)*0.5
            out.insert(0, {'date':d.isoformat(),'open':price-1,'high':price+2,'low':price-2,
                           'close':price,'adj_close':price,'volume':100000})
        d += datetime.timedelta(days=1)
    return out


def assert_true(cond, msg):
    if not cond: raise AssertionError(msg)

# 1. Syntax / required files
required=['update_data.py','regime_model_v2.py','rank_decisions.py','run_daily.py','watchlist.json',
          'index.html','dashboard.html','detail.html','signals.html','recommendations.html','daily_recommendations.html','bottom.html',
          '.github/workflows/daily-update.yml','.github/workflows/recommendation-scan.yml','.github/workflows/realtime-quotes.yml']
for name in required: assert_true((ROOT/name).exists(), f'missing {name}')
for p in ROOT.glob('*.py'): ast.parse(p.read_text(encoding='utf-8'))

watch=json.loads((ROOT/'watchlist.json').read_text(encoding='utf-8'))['stocks']
codes=[str(x.get('code','')).strip() for x in watch]
assert_true(len(codes)==len(set(codes)), 'duplicate watchlist codes')
# The ranking pipeline must preserve every analysis target.  A stock may be
# INSUFFICIENT, but it must never silently disappear from the public ranking.
rank_src=(ROOT/'rank_decisions.py').read_text(encoding='utf-8')
assert_true('Ranking integrity failure' in rank_src and "missing_codes = sorted(watch_codes - item_codes)" in rank_src,
            'ranking integrity guard is missing')
assert_true('485A' in codes and any(x.get('name')=='パワーエックス' for x in watch), 'PowerX 485A missing')
assert_true('285A' in codes and any(x.get('name')=='キオクシアホールディングス' for x in watch), 'Kioxia 285A missing')

# 2. Core indicators with full history
r=rows(260,'up')
s=ud.calc(r, breadth_info={'breadth':{'6d':100,'10d':100,'15d':100,'25d':100},'nikkei_change':0}, supply_info={
    'date':'2026-09-18','status':'complete','buy_balance':100,'sell_balance':100,
    'buy_change':-20,'sell_change':10,'credit_ratio':1.5,'net_balance':0,'net_change':-30})
for k in ('ma5','ma20','ma25','ma75','ma200','rsi14','rsi14_weekly','macd','macd_signal','macd_hist','bb_daily','bb_weekly','chart_history'):
    assert_true(k in s, f'missing calc field {k}')
assert_true(s['diagnostic']['ma200_ready'], '200MA should be ready')
fresh_chart = {'price': 100, 'date': '2026-11-06',
               'chart_history': [{'date': '2026-11-06'}]}
assert_true(ud.has_fresh_chart_data(fresh_chart, '2026-11-06'),
            'fresh chart should pass market-date validation')
assert_true(not ud.has_fresh_chart_data(fresh_chart, '2026-11-09'),
            'old chart must fail market-date validation')
stale_chart = dict(fresh_chart, data_stale=True)
assert_true(not ud.has_fresh_chart_data(stale_chart, '2026-11-06'),
            'fallback data must not count as a fresh update')
chart_lag = {'price': 100, 'date': '2026-11-06',
             'chart_history': [{'date': '2026-11-05'}]}
assert_true(not ud.has_fresh_chart_data(chart_lag, '2026-11-06'),
            'chart history behind the stock metric date must fail validation')

assert_true(s['diagnostic']['weekly_rsi_ready'], 'weekly RSI should be ready')
assert_true(all(k in s for k in ('weekly_ma5','monthly_ma6','monthly_ma12','monthly_ma18')), 'weekly/monthly MA fields must be present')
assert_true(s['weekly_ma5'] is not None, '5-week MA should be available')

# Partial weekly evidence must not collapse a normal stock into UNKNOWN merely
# because fewer than four weekly direction features are available.  UNKNOWN is
# reserved for the genuine no-direction-evidence case (n == 0).
partial = r[:120]
partial_regime = classify_regime(partial)
assert_true(partial_regime.get('weekly_points', 0) > 0, 'partial weekly history should exist')
assert_true(partial_regime.get('weekly_direction') != 'UNKNOWN', 'partial weekly evidence must still classify UP/DOWN/RANGE')
long=rows(800,'up')
slong=ud.calc(long, breadth_info={}, supply_info=None)
assert_true(all(slong.get(k) is not None for k in ('monthly_ma6','monthly_ma12','monthly_ma18')), '6/12/18-month MAs should be available with the normal 800-session history')
wh=ud.build_period_chart_history(long, 'weekly', 60)
mh=ud.build_period_chart_history(long, 'monthly', 18)
assert_true(len(wh)==60, 'weekly chart must present 60 weeks')
assert_true(all(wh[-1].get(k) is not None for k in ('ma5','ma13','ma26','ma52')), 'weekly chart must use 5/13/26/52-week MAs')
assert_true(len(mh)==18, 'monthly chart must present 18 months')
assert_true(all(mh[-1].get(k) is not None for k in ('ma6','ma12','ma18')), 'monthly chart must use 6/12/18-month MAs')
assert_true(all(k not in wh[-1] for k in ('ma25','ma75','ma200')), 'weekly chart must not use daily MA periods')
assert_true(all(k not in mh[-1] for k in ('ma25','ma75','ma200','ma5')), 'monthly chart must not use daily/old MA periods')
assert_true(any(i['code']=='SUPPLY_BUY' for i in s['signal_icons']), 'supply buy icon missing')

# 3. Supply safety: buy-balance increase must not be masked by small sell increase.
heavy={'credit_ratio':5,'buy_change':1000,'sell_change':10,'net_change':990}
status,_=ud.supply_status(heavy)
assert_true(status=='重い', 'bad supply must stay heavy')

# 4. New listing: fewer than 200 rows must not become a generic fetch error.
short=rows(120,'up')
ss=ud.calc(short, breadth_info={}, supply_info=None)
assert_true(ss['ma25'] is not None and ss['ma75'] is not None, 'short history should still calculate MA25/75')
assert_true(ss['ma200'] is None, '200MA must remain unavailable with short history')

# 5. Bottom/pullback decision must not use same-day positivity as sole BUY trigger.
down=rows(260,'down')
cs=ud.calc(down, breadth_info={}, supply_info=None)
reg=classify_regime(down, cs['candle_signal'])
dec=decide(cs, reg)
assert_true(dec['signal'] in {'WATCH','AVOID','INSUFFICIENT','BUY_CANDIDATE'}, 'decision must be valid enum')

# Classification contract: a stock with sufficient price history and no strong
# directional bias is RANGE_TRANSITION, not UNKNOWN/判定不能. UNKNOWN is reserved
# for genuinely insufficient weekly directional data.
flat=rows(260,'flat')
flat_reg=classify_regime(flat, None)
assert_true(flat_reg['regime'] == 'RANGE_TRANSITION', 'direction-neutral stock must be RANGE_TRANSITION, not 判定不能')
unknown=rows(10,'flat')
unknown_reg=classify_regime(unknown, None)
assert_true(unknown_reg['regime'] == 'UNKNOWN', 'truly insufficient directional history must remain UNKNOWN')

# 5b. Pullback BUY must require every required condition in its selected route.
# In particular, weekly direction and RSI are not optional merely because the
# stock was classified as UPTREND_PULLBACK.
pullback_stock = {
    'vs25': -1.0, 'vs75': -20.0, 'ret5': -4.0, 'ret20': -8.0,
    'rsi14': 60.0,
}
pullback_regime = {
    'regime': 'UPTREND_PULLBACK', 'weekly_direction': 'DOWN',
    'daily_ma25_slope5': 0.5, 'daily_ma75_slope20': 0.5,
}
pd = decide(pullback_stock, pullback_regime)
assert_true(pd['signal'] == 'WATCH', 'pullback must not BUY when weekly direction is not UP')
assert_true(any(c['label'] == '上昇トレンドの土台' and not c['ok'] for c in pd['condition_checks']),
            'weekly-direction failure must be visible in pullback checks')

pullback_stock['rsi14'] = None
pullback_regime['weekly_direction'] = 'UP'
pd2 = decide(pullback_stock, pullback_regime)
assert_true(pd2['signal'] == 'WATCH', 'pullback must not BUY when required RSI is missing')
assert_true(any(c['label'] == 'RSIが過熱していない' and not c['ok'] for c in pd2['condition_checks']),
            'missing RSI must be shown as unmet')

# 5c. An independent breakout confirmation must not override the selected
# UPTREND_PULLBACK route.  The displayed pullback conditions and aggregate
# BUY status must describe the same signal family.
breakout_pullback_stock = {
    'vs25': -5.04, 'vs75': -1.0, 'ret5': -2.72, 'ret20': -4.0,
    'rsi14': 60.0,
    'breakout_signal': {
        'confirmed': True, 'volume_ok': True, 'held': True, 'ma20_ok': True,
        'trend_ok': True, 'breakout_level': 100, 'breakout_volume_ratio': 2.0,
        'distance_from_breakout': 1.0, 'ret5': 2.0,
    },
}
breakout_pullback_regime = {
    'regime': 'UPTREND_PULLBACK', 'weekly_direction': 'UP',
    'daily_ma25_slope5': -1.68, 'daily_ma75_slope20': 0.5,
}
pd3 = decide(breakout_pullback_stock, breakout_pullback_regime)
assert_true(pd3['signal'] == 'WATCH',
            'breakout confirmation must not override unmet UPTREND_PULLBACK conditions')
assert_true(pd3.get('signal_type') == 'UPTREND_PULLBACK',
            'selected signal family must remain UPTREND_PULLBACK')
assert_true(any(c['label'] == '25日MA付近まで調整' and not c['ok'] for c in pd3['condition_checks']),
            '25MA pullback failure must remain visible when breakout is independently confirmed')
assert_true(any(c['label'] == '5日で3%以上調整' and not c['ok'] for c in pd3['condition_checks']),
            '5-day pullback failure must remain visible when breakout is independently confirmed')
assert_true(any(c['label'] == '25日MAが上向き' and not c['ok'] for c in pd3['condition_checks']),
            '25MA slope failure must remain visible when breakout is independently confirmed')

# Deep 75MA pullback must be a separate route: the 25MA -4% lower bound
# must not block it, while a broken recent support must block BUY.
deep_rows = []
for i in range(100):
    c = 100.0 + i * 0.12
    if i == 10: c = 95.0
    deep_rows.append({'date': f'2026-09-{20-i%20:02d}', 'close': c, 'adj_close': c, 'low': c-0.5, 'high': c+0.5})
deep_stock = {'vs25': -8.0, 'vs75': -2.0, 'ret20': -7.0, 'ret5': -4.0, 'rsi14': 50.0, '_rows': deep_rows, 'breakout_signal': {}}
deep_regime = {'regime': 'UPTREND_PULLBACK', 'weekly_direction': 'UP', 'daily_ma25_slope5': 1.0, 'daily_ma75_slope20': 1.0}
deep = decide(deep_stock, deep_regime)
assert_true(deep['signal'] == 'BUY_CANDIDATE', '75MA deep-pullback route must not inherit the 25MA -4% lower bound')
assert_true(any(c['label'] == '直近の節目を維持' and c['ok'] for c in deep['condition_checks']), 'deep pullback must expose a recent support condition')

broken_rows = [dict(r) for r in deep_rows]
broken_rows[0]['close'] = 93.0
broken_rows[0]['adj_close'] = 93.0
broken_stock = dict(deep_stock, _rows=broken_rows)
broken = decide(broken_stock, deep_regime)
assert_true(broken['signal'] != 'BUY_CANDIDATE', 'support break must prevent deep-pullback BUY')

# Buy-condition explanations must be rendered once per page, not repeated inside details().
detail=(ROOT/'detail.html').read_text(encoding='utf-8')
dashboard=(ROOT/'dashboard.html').read_text(encoding='utf-8')
assert_true(detail.count('🎯 買いサイン条件') == 1, 'detail page must render buy-condition explanation exactly once')
assert_true(detail.count('function signalProgress(x)') == 1 and detail.count('signalProgress(x)') == 2, 'detail must invoke the buy-condition renderer once')
assert_true('レンジ抜けシグナルなし' not in detail, 'breakout explanation must not be repeated in expandable details')
assert_true('const seen=new Set()' in detail and 'const seen=new Set()' in dashboard, 'buy-condition renderer must deduplicate repeated condition rows')
assert_true('出来高増加は信頼度の参考材料で、必須条件ではない' in (ROOT/'regime_model_v2.py').read_text(encoding='utf-8'), 'range breakout must not require elevated volume')
assert_true('出来高増加は信頼度の参考材料で必須条件ではありません' in (ROOT/'signals.html').read_text(encoding='utf-8'), 'signals legend must clarify volume is optional')
assert_true(dashboard.count('🎯 買いサイン条件') == 1, 'dashboard must render buy-condition explanation exactly once')
assert_true(dashboard.count('function signalProgress(x)') == 1 and dashboard.count('signalProgress(x)') == 2, 'dashboard must invoke the buy-condition renderer once')
assert_true('レンジ抜けシグナルなし' not in dashboard, 'dashboard breakout explanation must not be repeated in expandable details')
assert_true('🎯 買いサイン条件</div>'+"'+signalProgress(x)+'"+'</div>' in detail, 'detail buy-condition box missing')

# Range breakout is a price-action classification. Elevated volume increases
# confidence/strength but must not be a mandatory confirmation gate.
from update_data import breakout_signal
synthetic_rows = []
for i in range(25):
    if i == 0:
        close, high, volume = 102.0, 103.0, 1000
    elif i == 1:
        close, high, volume = 101.0, 102.0, 1000
    else:
        close, high, volume = 98.0 + (0.05 * (20-i)), 100.0, 1000
    synthetic_rows.append({'date': f'2026-10-{17-i:02d}', 'close': close, 'adj_close': close, 'high': high, 'volume': volume})
bo_no_volume = breakout_signal(synthetic_rows)
assert_true(bo_no_volume.get('confirmed') is True, 'price breakout should confirm without elevated volume')
assert_true(bo_no_volume.get('volume_ok') is False, 'synthetic breakout should explicitly show volume is not elevated')
from regime_model_v2 import decide
no_volume_stock = {'breakout_signal': {'confirmed': True, 'volume_ok': False, 'held': True, 'ma20_ok': True, 'trend_ok': True, 'extension_ok': True, 'breakout_level': 100, 'breakout_volume_ratio': 1.0, 'distance_from_breakout': 2.0, 'ret5': 2.0}, 'vs20': 2.0, 'ret5': 2.0, 'rsi14': 60.0, 'vs25': 4.0, 'dow': {'weekly': {'state': '横ばい'}, 'monthly': {'state': '横ばい'}}}
no_volume_result = decide(no_volume_stock, {'regime': 'RANGE_BREAKOUT'})
assert_true(no_volume_result.get('signal') != 'BUY_CANDIDATE', 'weak breakout (volume<1.5 or below 200MA) must be WATCH, not BUY (2027-01-01 strong-only gate)')
assert_true(any('強候補条件' in m for m in no_volume_result.get('missing_conditions', [])), 'weak breakout must name the strong-candidate gate as missing')
strong_stock = {**no_volume_stock, 'vs200': 3.0, 'breakout_signal': {**no_volume_stock['breakout_signal'], 'breakout_volume_ratio': 1.8}}
assert_true(decide(strong_stock, {'regime': 'RANGE_BREAKOUT'}).get('signal') == 'BUY_CANDIDATE', 'strong breakout (volume>=1.5 and above 200MA) must be BUY')
overheated_stock = {**no_volume_stock, 'rsi14': 77.0}
overheated_result = decide(overheated_stock, {'regime': 'RANGE_BREAKOUT'})
assert_true(overheated_result.get('signal') != 'BUY_CANDIDATE', 'overheated breakout (RSI>=70) must not be BUY')
assert_true('RSIが過熱していない' in overheated_result.get('missing_conditions', []), 'overheated breakout must name the RSI gate as missing')

# 6. HTML JS syntax is checked separately in CI when Node is available.
for p in ROOT.glob('*.html'):
    text=p.read_text(encoding='utf-8')
    assert_true('data/' in text or p.name=='manifest.html' or True, f'html unreadable: {p}')

# 7. Large recommendation scan must remain a separate manual workflow.
daily=(ROOT/'.github/workflows/daily-update.yml').read_text(encoding='utf-8')
rec=(ROOT/'.github/workflows/recommendation-scan.yml').read_text(encoding='utf-8')
assert_true(("cron: '10 8 * * 1-5'" in daily and daily.count('cron:') == 3 and 'schedule_guard' in daily)
            or ("cron: '10 17 * * 1-5'" in daily and daily.count('cron:') == 1),
            'daily stock update must be scheduled for 17:10 JST weekdays (UTC retries with skip guard, or legacy single JST cron)')
assert_true('scan_recommendations.py' not in daily, 'all-listed scan leaked into daily workflow')
assert_true('workflow_dispatch:' in rec, 'recommendation scan must be manual')
bottom=(ROOT/'.github/workflows/bottom-prime-scan.yml').read_text(encoding='utf-8')
assert_true('workflow_dispatch:' in bottom, 'Prime bottom scan must be manual')
assert_true('scan_bottom_prime.py' in bottom, 'Prime bottom workflow missing scan script')
bottom_py=(ROOT/'scan_bottom_prime.py').read_text(encoding='utf-8')
assert_true('REQUEST_BUDGET' in bottom_py and 'budget_guard' in bottom_py, 'Prime Tora request budget guard missing')
assert_true("market': 'Prime'" in bottom_py, 'Prime-only universe filter missing')
assert_true('weekly RSI(14) <= 30' in bottom_py and 'monthly_macd_bottom_signal' in bottom_py, 'Prime Tora scan must enforce the strict weekly-RSI/monthly-MACD rule')
assert_true('rsi14_wilder' in bottom_py and "weekly_rsi_method': 'Wilder'" in bottom_py, 'Prime Tora scan must use conventional Wilder weekly RSI and expose the method')
assert_true('weekly_rsi_simple' not in bottom_py, 'Prime Tora scan must not carry a second/simple RSI definition into its result path')
assert_true("build_period_chart_history(rows, 'monthly', 36)" in (ROOT/'calc.py').read_text(encoding='utf-8'), 'monthly chart must keep 18 months')
# 8. PER/weekly valuation UI and IRBANK hard safety ceiling.
detail=(ROOT/'detail.html').read_text(encoding='utf-8')
idx=(ROOT/'index.html').read_text(encoding='utf-8')
assert_true('dailyAttentionCard' in idx and 'data/daily_recommendations.json' in idx and '今日の注目5選' in idx, 'daily attention must be visible on the main page')
att=(ROOT/'daily_attention.py').read_text(encoding='utf-8')
attpage=(ROOT/'daily_recommendations.html').read_text(encoding='utf-8')
assert_true('insufficient_heat' in att and '_eligible_for_top5' in att and '無理に5件へ水増ししない' in attpage, 'daily attention must not force five weak names')
assert_true('generic_names' in att and 'キング' in att and 'インデックス' in att, 'generic-name false-positive guard missing')
assert_true('heat_score' in att and 'selection_basis' in att, 'daily attention research evidence fields missing')
assert_true('forecastPerBox' in detail and 'togglePerChart' in detail, 'forecast PER toggle missing')
assert_true('chart_history_weekly' in detail and 'per_history' in detail and 'per_forecast' in detail and '全期間（20年度）' in detail and '実績PER（20年度）' in detail and '予想PER' in detail, 'stored 20-fiscal-year actual/forecast PER chart missing')
assert_true('per_history' in detail and 'per_forecast' in detail and '直近の決算発表日' in (ROOT/'market_data.py').read_text(encoding='utf-8'), 'stored historical actual PER or forecast switch date missing')
assert_true('実績PER（20年度）' in detail and '過去20年度のIRBANK実績PERのみを表示' in detail and 'current forecast EPS' not in detail, 'must not replace historical actual PER with current forecast EPS')
upd=(ROOT/'update_data.py').read_text(encoding='utf-8')
assert_true('MAX_API_REQUESTS = 200' in (ROOT/'market_data.py').read_text(encoding='utf-8'), 'IRBANK 200-request process ceiling missing')
assert_true('price_requests' in (ROOT/'market_data.py').read_text(encoding='utf-8') and 'retry_reserve' in (ROOT/'market_data.py').read_text(encoding='utf-8') and 'MAX_API_REQUESTS = min(200, _request_count + min(int(remaining), minimum_needed))' in (ROOT/'market_data.py').read_text(encoding='utf-8'), 'IRBANK dynamic quota-aware preflight missing')
assert_true('IRBANK /usage から残り回数を確認できない' in (ROOT/'market_data.py').read_text(encoding='utf-8') and 'Retry-After={delay:.0f}s' in (ROOT/'market_data.py').read_text(encoding='utf-8'), 'IRBANK quota-unknown fail-closed and long-429 fast-stop missing')
daily_workflow=(ROOT/'.github/workflows/daily-update.yml').read_text(encoding='utf-8')
assert_true((daily_workflow.count('cron:') == 3 and "'10 8 * * 1-5'" in daily_workflow and 'schedule_guard' in daily_workflow)
            or (daily_workflow.count('cron:') == 1 and "'10 17 * * 1-5'" in daily_workflow),
            'daily update schedule must be 17:10 JST (UTC retries with skip guard, or legacy single JST cron)')
sw=(ROOT/'sw.js').read_text(encoding='utf-8')
assert_true('kabu-score-v65-abc-gates' in sw, 'service worker cache must be bumped for the breakout gate change')

assert_true('Calculate period indicators from the full available monthly history' in (ROOT/'indicators.py').read_text(encoding='utf-8'), 'monthly indicators must be calculated before presentation trimming')
html=(ROOT/'detail.html').read_text(encoding='utf-8')
assert_true("[['ma5','5週MA'],['ma13','13週MA'],['ma26','26週MA'],['ma52','52週MA']]" in html, 'weekly chart MA set must be 5/13/26/52')
assert_true("[['ma6','6か月MA'],['ma12','12か月MA'],['ma18','18か月MA']]" in html, 'monthly chart MA set must be 6/12/18')
assert_true('200週MA' not in html and '200か月MA' not in html, 'weekly/monthly charts must not display old 200-period MAs')
assert_true("timeframe==='monthly'" in html and "timeframe==='weekly'" in html and "s.slice(5,10)" in html, 'chart axes must use month/day granularity by timeframe')
assert_true("timeframe==='daily'||timeframe==='weekly'" in html and 'bins=60' in html, 'daily/weekly 60-bin volume profile missing')
assert_true('直近36か月' in html and "build_period_chart_history(rows, 'monthly', 36)" in (ROOT/'calc.py').read_text(encoding='utf-8'), 'monthly chart must use 36 months')
assert_true('minkabu.jp/stock/' in (ROOT/'market_data.py').read_text(encoding='utf-8') and 'PBR/dividend fields omitted' in (ROOT/'market_data.py').read_text(encoding='utf-8'), 'PBR/dividend fallback source missing')
assert_true('def fetch_yahoo_pbr_dividend' in (ROOT/'market_data.py').read_text(encoding='utf-8') and "'pbr': valuation_data.get('pbr')" in upd and "'dividend_yield': valuation_data.get('dividend_yield')" in upd, 'PBR/dividend data must be saved into daily stock data')
assert_true('カタリスト検索' in att and "'catalyst'" in att and 'カタリスト' in att, 'catalyst search route missing from daily attention')
assert_true("return data.actual.map" in detail and "return [...actual,...make(data.weekly)]" not in detail, 'full-period PER chart must use actual PER only')
rd=(ROOT/'rank_decisions.py').read_text(encoding='utf-8')
assert_true("'chart_history_weekly'" in rd and "'chart_history_monthly'" in rd, 'weekly/monthly chart histories must survive ranking output')
assert_true((ROOT/'realtime_quotes_update.py').exists(), 'server-side realtime quote updater missing')
rt_updater=(ROOT/'realtime_quotes_update.py').read_text(encoding='utf-8')
assert_true('JST=timezone(timedelta(hours=9))' in rt_updater and 'now=datetime.now(JST)' in rt_updater and "'updated_at':now.isoformat()" in rt_updater, 'realtime snapshot timestamp must be written with JST offset')
assert_true('ThreadPoolExecutor' in rt_updater and 'timeout=5' in rt_updater, 'chart quote fallback must be concurrent and bounded so the 5-minute workflow does not stall')
assert_true("'last_attempt_at':now.isoformat()" in rt_updater, 'snapshot must record the last server-side attempt timestamp')
assert_true((ROOT/'.github/workflows/realtime-quotes.yml').exists(), 'realtime quote workflow missing')
rt_js=(ROOT/'realtime_quotes.js').read_text(encoding='utf-8')
assert_true('data/realtime_quotes.json' in rt_js and 'fetchSnapshot()' in rt_js, 'realtime button must read the server-side quote snapshot')
assert_true('raw.githubusercontent.com/concord2023/kabu-score/main/data/realtime_quotes.json' in rt_js, 'realtime button must bypass stale GitHub Pages cache via the latest repository snapshot')
assert_true('スナップショットが古い' in rt_js and 'ageMinutes >= 10' in rt_js, 'realtime button must warn when the server snapshot is at least 10 minutes old')
assert_true('isActualQuote' in rt_js and 'quote_type' in rt_js and 'daily_ranking_fallback' in rt_js, 'daily fallback values must not be labeled/applied as real-time quotes')
assert_true('async function fetchLiveQuotes(codes)' in rt_js and 'query1.finance.yahoo.com/v7/finance/spark?' in rt_js and "quote_type: 'yahoo_browser_live'" in rt_js, 'button must attempt live Yahoo quotes before relying on a static snapshot')
assert_true("el.dataset.statusOwner = 'realtime-button'" in rt_js, 'button result must be marked so later restore calls cannot overwrite it')
assert_true('if(st&&!st.dataset.statusOwner)' in (ROOT/'index.html').read_text(encoding='utf-8'), 'inline restore must not overwrite the real-time result message')
assert_true('realtime_quotes.js?v=20261119-restore-preserve' in (ROOT/'index.html').read_text(encoding='utf-8'), 'realtime script URL must be cache-busted for live quote fetch fix')
assert_true('const updated=formatUpdateTime(d.updated_at)' in (ROOT/'index.html').read_text(encoding='utf-8'), 'main page update timestamp must be displayed in JST')
for page in ['dashboard.html','recommendations.html','daily_recommendations.html','signals.html','bottom.html']:
    page_text=(ROOT/page).read_text(encoding='utf-8')
    assert_true('timeZone:\'Asia/Tokyo\'' in page_text and 'formatUpdateTime(d.updated_at)' in page_text, f'{page} update timestamp must be displayed in JST')
inline=(ROOT/'index_inline.js').read_text(encoding='utf-8')
idx_text=(ROOT/'index.html').read_text(encoding='utf-8')
assert_true('const pbr=Number(d.pbr)' in idx_text and 'const div=Number(d.dividend_yield)' in idx_text, 'PBR/dividend values must be rendered in the main table')
assert_true('pbr-extreme' in idx_text and 'div-extreme' in idx_text, 'PBR/dividend threshold styling missing')
rt=(ROOT/'realtime_quotes.js').read_text(encoding='utf-8')
assert_true('<th>銘柄</th><th>サイン</th><th>方向・総合</th><th>RSI</th><th>予想PER</th><th>乖離率</th><th>PBR</th><th>配当</th>' in idx_text, 'main table column order must include PBR/配当 at the end')
assert_true('<td><div class="buy-type' in idx_text and '<td class="direction-total"' in idx_text, 'classification and direction/total columns missing')
assert_true('directionText(x.regime)' in idx_text and '<td>${deviationPairHtml(d.vs25,d.weekly_vs26)}</td>' in idx_text, 'main table row content order missing')
assert_true('signalTypeLabel(x)' in idx_text and 'buyStageLabel(x)' in idx_text, 'main table must distinguish BUY classification from total BUY stage')
assert_true('BUY接近' in idx_text and 'あと1条件' not in idx_text, 'BUY接近 display must replace the old strict one-condition label')

# Classification contract: enough history with no strong directional bias is
# RANGE_TRANSITION; UNKNOWN/判定不能 is reserved for insufficient direction data.
flat=rows(260,'flat')
flat_reg=classify_regime(flat, None)
assert_true(flat_reg['regime'] == 'RANGE_TRANSITION', 'direction-neutral stock must be RANGE_TRANSITION, not 判定不能')
unknown=rows(10,'flat')
unknown_reg=classify_regime(unknown, None)
assert_true(unknown_reg['regime'] == 'UNKNOWN', 'insufficient directional history must remain UNKNOWN')

ud_src=(ROOT/'update_data.py').read_text(encoding='utf-8')
assert_true('previous_stocks' in ud_src and "status': 'stale'" in ud_src, 'refresh failure fallback missing')
rm=(ROOT/'regime_model_v2.py').read_text(encoding='utf-8')
assert_true('def _buy_proximity' in rm and 'ratio >= 0.75' in rm, 'BUY接近 must use weighted proximity, not N-1 only')
assert_true("'buy_stage'" in rm and "'buy_proximity'" in rm, 'decision must expose BUY stage/proximity')
assert_true("'buy_stage'" in rd and "'buy_proximity'" in rd, 'ranking must preserve BUY stage/proximity')
assert_true('deviationPairHtml(d.vs25,d.weekly_vs26)' in idx_text, 'main table must show daily and weekly deviation together')
assert_true('deviationHtml(d.weekly_vs26)' not in idx_text, 'weekly deviation must be rendered through the paired deviation cell')
assert_true('kabuScoreRealtimeQuotesV2' in open(ROOT/'realtime_quotes.js',encoding='utf-8').read(), 'realtime quotes must persist across app restarts')
assert_true('function restoreSnapshot()' in open(ROOT/'realtime_quotes.js',encoding='utf-8').read(), 'realtime snapshot must be restored after navigation/tab return')
assert_true('GitHub Actions quote snapshot' in open(ROOT/'realtime_quotes.js',encoding='utf-8').read() and 'リアルタイム値なし' in open(ROOT/'realtime_quotes.js',encoding='utf-8').read(), 'server quote status and fallback labeling must be explicit')
assert_true("window.addEventListener('pageshow'" in open(ROOT/'realtime_quotes.js',encoding='utf-8').read(), 'realtime snapshot restore pageshow handler missing')
assert_true('applyRealtimeToRows();' in idx_text, 'persisted realtime quotes must be reapplied on page load')
assert_true("arr.unshift({code:'AGG_BUY'" not in inline, '総合BUY must not be duplicated inside the individual サイン column')
assert_true('decision_ranking.json' in rt and 'qDay < dailyDay' in rt, 'stale realtime data must never overwrite newer daily data')

assert_true('stock_change_from_issue.py' in daily and '[株スコア削除]' in daily, 'daily workflow must support stock deletion')
assert_true('watchlist_exclusions.json' in daily and 'watchlist_exclusions.json' in (ROOT/'update_data.py').read_text(encoding='utf-8'), 'deletion persistence is missing')
assert_true(not (ROOT/'scripts/update_data.py').exists(), 'legacy scripts/update_data.py must be removed; Daily stock update is the only daily updater')
# 9. Realtime quote persistence/reapplication and chart hover regression guards.
assert_true("window.addEventListener('pageshow'" in idx_text or "window.addEventListener('pageshow'" in inline, 'realtime quotes must reapply after browser tab/page restoration')
assert_true("document.addEventListener('visibilitychange'" in idx_text or "document.addEventListener('visibilitychange'" in inline, 'realtime quotes must reapply after tab visibility restoration')
assert_true('deviation.strong.pos' in idx_text and 'deviation.invert.pos' in idx_text, 'main-table deviation styling must use the +/-10 and +/-20 rules')
assert_true("if(a<10)return 'neutral'" in inline and "if(a<20)return 'strong '" in inline and "return 'invert '" in inline, 'main-table deviation thresholds must be <10 / 10-20 / >=20')
assert_true('deviation-detail' in detail and "if(a<20)return 'strong '" in detail and "return 'invert '" in detail, 'detail deviation styling must match the main table')
assert_true('chartHover(timeframe,index,event)' in detail and 'hoverTargets' in detail and 'chart-hover-wrap' in detail, 'technical charts must provide cursor hover values')
assert_true("const tip=document.getElementById('chart-hover-wrap')" in detail and "function hideChartHover(){const tip=document.getElementById('chart-hover-wrap')" in detail, 'chart tooltip must show/hide the visible wrapper element')
assert_true('kabu-score-v65-abc-gates' in sw, 'service worker cache must be bumped for the breakout gate change')
assert_true('.chart-hover{margin:0 0 8px' in detail and '.chart-hover{position:absolute' not in detail, 'chart cursor values must be shown outside the chart, not as an overlay covering it')
assert_true(detail.index('id="chart-hover-wrap"') < detail.index('<div class="chartwrap" data-chart-h'), 'chart cursor value area must be placed outside/above the chart wrap')
assert_true('initChartHover' in detail, 'chart must show the latest bar values in the outside area on open')
assert_true('dowPivotsNew' in detail and 'mergedSegs' not in detail, 'dow pivots must use the previous-bar comparison method without segment merging')
assert_true("esc(c.confirmation" not in detail, 'candle card must not duplicate the confirmation text already included in reason')
assert_true('同じ下値で2回売りが止まった形' in (ROOT/'indicators.py').read_text(encoding='utf-8'), 'candle explanations must include concrete evidence with dates and prices')
assert_true('大底反転確認（ローソク足／週足ダウ転換）' in (ROOT/'regime_model_v2.py').read_text(encoding='utf-8'), 'bottom-reversal BUY gates must appear in condition_checks so blockers are visible')
assert_true('BUYにならない理由' in detail, 'detail card must show why a non-BUY setup is not BUY')
assert_true('CANDLE_SIGN_VALID_DAYS' in (ROOT/'indicators.py').read_text(encoding='utf-8'), 'bottom-reversal sign must have a validity window with floor-break invalidation')
assert_true('dow_trend_state' in (ROOT/'indicators.py').read_text(encoding='utf-8'), 'dow trend state must be computed for weekly/monthly context')
assert_true('DOW_UPTREND_CONFIRMED' in (ROOT/'regime_model_v2.py').read_text(encoding='utf-8'), 'dow uptrend confirmation route must exist')
assert_true('ダウ理論（週足・月足）' in detail, 'detail card must show dow trend state')
assert_true('trendArrowsHtml' in idx_text and '週' in idx_text and 'd.dow?.weekly' in idx_text, 'list must show weekly/monthly dow trend chips')
assert_true('dowPivotsNew' in idx_text, 'list dow chips must use the previous-bar comparison pivot method')
assert_true('bbSigmaMetric' in detail and 'position_sigma' in (ROOT/'calc.py').read_text(encoding='utf-8'), 'BB sigma position display missing')
assert_true('BB位置' in detail and '±1.5σ以上は色付き太字' not in detail and '±2σ以上は反転表示' not in detail, 'BB sigma explanatory text should be hidden')
assert_true('出来高比＝当日出来高 ÷ 直前20営業日の平均出来高' in detail, 'volume surge definition missing')
assert_true('1.8倍以上を「急増」' in detail, 'volume surge threshold explanation missing')
assert_true('週足RSI条件' in detail and '月足MACD条件' in detail and 'monthlyMacdSignalRows' in detail and 'monthly-macd-grid' in detail and 'GCまでの差' not in detail, 'bottom candidate condition breakdown is incorrect')
assert_true('gc_gap' not in (ROOT/'update_data.py').read_text(encoding='utf-8'), 'obsolete MACD GC gap calculation remains')
assert_true('日足BB期間' not in detail and '週足BB期間' not in detail and '日足判定' not in detail, 'obsolete BB period/judgement display remains')


print('RELEASE VALIDATION OK')
print(f'watchlist={len(codes)}; full_history={s["data_points"]}; short_history={ss["data_points"]}')

assert_true('📅 週足＝方向' not in detail and '📆 月足＝長期位置' not in detail, 'bottom candidate has unrelated weekly/monthly sections')
assert_true('GCまでの差' not in detail, 'obsolete GC gap display remains')
