from __future__ import annotations
from statistics import mean
from collections import defaultdict
from datetime import datetime


def _f(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _close(row):
    return _f(row.get('adj_close') if row.get('adj_close') is not None else row.get('close'))


def _weekly_closes(rows):
    buckets = defaultdict(list)
    for r in rows:
        d = r.get('date')
        c = _close(r)
        if not d or c is None:
            continue
        try:
            dt = datetime.strptime(d, '%Y-%m-%d')
        except ValueError:
            continue
        y, w, _ = dt.isocalendar()
        buckets[(y, w)].append((dt, c))
    out = []
    for key, vals in buckets.items():
        vals.sort(key=lambda x: x[0])
        out.append({'date': vals[-1][0].date().isoformat(), 'close': vals[-1][1]})
    out.sort(key=lambda x: x['date'], reverse=True)
    return out


def _ma(vals, n):
    return mean(vals[:n]) if len(vals) >= n else None


def _pct(a, b):
    return (a / b - 1) * 100 if a is not None and b not in (None, 0) else None


def _pullback_support(rows, breakout_signal=None):
    """Find the nearest meaningful support below the current close.

    This is intentionally conservative: use recent swing lows and, when the
    current price is still above it, a recent breakout/range level.  A moving
    average is handled separately by the 75MA condition.  The goal is not to
    predict an exact bottom, but to avoid treating a deep pullback as a BUY
    after the stock has already broken an obvious nearby floor.
    """
    vals = []
    for r in rows or []:
        c = _close(r)
        lo = _f(r.get('low'))
        if c is not None and lo is not None:
            vals.append((r.get('date'), c, lo))
    if not vals:
        return {'level': None, 'kind': None, 'broken': False, 'near': False}
    close = vals[0][1]
    candidates = []
    # Local swing lows from roughly the last three months.  Rows are newest
    # first, so a swing low needs two sessions on each side.
    max_i = min(len(vals) - 3, 60)
    for i in range(2, max_i + 1):
        lo = vals[i][2]
        if lo <= vals[i-1][2] and lo <= vals[i+1][2] and lo <= vals[i-2][2] and lo <= vals[i+2][2]:
            if lo <= close * 1.02:
                candidates.append((lo, f"直近安値({vals[i][0] or '—'})"))
    bo = breakout_signal or {}
    level = _f(bo.get('breakout_level'))
    if level is not None and level <= close * 1.02:
        candidates.append((level, '直近レンジ上限・ブレイク水準'))
    if not candidates:
        return {'level': None, 'kind': None, 'broken': False, 'near': False}
    # Highest support below the current price is the closest meaningful floor.
    below = [x for x in candidates if x[0] <= close]
    chosen = max(below, key=lambda x: x[0]) if below else min(candidates, key=lambda x: abs(x[0] - close))
    support = chosen[0]
    prev_close = vals[1][1] if len(vals) > 1 else None
    # A single intraday/wick break is not enough.  Treat a close ~1% below the
    # level, or two consecutive closes below it, as a meaningful break.
    broken = close < support * 0.99 or (prev_close is not None and prev_close < support and close < support)
    near = abs(close / support - 1) <= 0.02 if support else False
    return {'level': support, 'kind': chosen[1], 'broken': broken, 'near': near}


def weekly_metrics(rows):
    ws = _weekly_closes(rows)
    vals = [x['close'] for x in ws]
    result = {'weekly_date': ws[0]['date'] if ws else None, 'weekly_points': len(vals)}
    for n in (5, 13, 26, 52):
        ma = _ma(vals, n)
        result[f'weekly_ma{n}'] = round(ma, 2) if ma is not None else None
        result[f'weekly_vs{n}'] = round(_pct(vals[0], ma), 2) if ma is not None else None
    for n in (13, 26):
        now = _ma(vals, n)
        old = _ma(vals[4:], n)
        result[f'weekly_ma{n}_slope4w'] = round(_pct(now, old), 2) if now is not None and old is not None else None
    return result


def classify_regime(rows, candle_signal=None, breakout_signal=None, dow=None):
    wm = weekly_metrics(rows)
    vals = [_close(r) for r in rows]
    vals = [x for x in vals if x is not None]
    close = vals[0] if vals else None
    # Moving averages include the current close. 20MA remains useful for
    # regime detection, while 25MA/75MA are used for the actual pullback
    # depth because those are common Japanese-market support references.
    daily_ma20 = mean(vals[:20]) if len(vals) >= 20 else None
    daily_ma20_old = mean(vals[5:25]) if len(vals) >= 25 else None
    daily_ma25 = mean(vals[:25]) if len(vals) >= 25 else None
    daily_ma25_old = mean(vals[5:30]) if len(vals) >= 30 else None
    daily_ma75 = mean(vals[:75]) if len(vals) >= 75 else None
    daily_ma75_old = mean(vals[20:95]) if len(vals) >= 95 else None
    vs20 = _pct(close, daily_ma20)
    vs25 = _pct(close, daily_ma25)
    vs75 = _pct(close, daily_ma75)
    ma20_slope5 = _pct(daily_ma20, daily_ma20_old)
    ma25_slope5 = _pct(daily_ma25, daily_ma25_old)
    ma75_slope20 = _pct(daily_ma75, daily_ma75_old)
    def ret(n): return _pct(vals[0], vals[n]) if len(vals) > n else None
    ret1, ret5, ret10, ret20 = ret(1), ret(5), ret(10), ret(20)

    features = []
    up = down = 0
    if wm['weekly_vs13'] is not None:
        features.append('13MA'); up += wm['weekly_vs13'] > 0; down += wm['weekly_vs13'] < 0
    if wm['weekly_vs26'] is not None:
        features.append('26MA'); up += wm['weekly_vs26'] > 0; down += wm['weekly_vs26'] < 0
    if wm['weekly_ma13'] is not None and wm['weekly_ma26'] is not None:
        features.append('MA13>MA26'); up += wm['weekly_ma13'] > wm['weekly_ma26']; down += wm['weekly_ma13'] < wm['weekly_ma26']
    if wm['weekly_ma13_slope4w'] is not None:
        features.append('MA13 slope'); up += wm['weekly_ma13_slope4w'] > 0; down += wm['weekly_ma13_slope4w'] < 0
    if wm['weekly_ma26_slope4w'] is not None:
        features.append('MA26 slope'); up += wm['weekly_ma26_slope4w'] > 0; down += wm['weekly_ma26_slope4w'] < 0
    if wm['weekly_vs52'] is not None:
        features.append('52MA'); up += wm['weekly_vs52'] > 0; down += wm['weekly_vs52'] < 0
    if wm['weekly_ma26'] is not None and wm['weekly_ma52'] is not None:
        features.append('MA26>MA52'); up += wm['weekly_ma26'] > wm['weekly_ma52']; down += wm['weekly_ma26'] < wm['weekly_ma52']
    n = len(features)
    # 判定不能は「データが少し足りない」ことではなく、優先判定を
    # 通しても方向性を分類できない場合だけに限定する。
    # 週足指標が4つ未満でも、利用できる指標に明確な上下があれば
    # その方向を採用し、上下が拮抗/中立ならレンジ・転換にする。
    # これにより、正常な株価履歴を持つ銘柄が UNKNOWN -> 判定不能に
    # 落ちて、一覧の指標まで空に見える回帰を防ぐ。
    if n == 0:
        weekly_dir = 'UNKNOWN'
    elif up / n >= 0.70 and up > down:
        weekly_dir = 'UP'
    elif down / n >= 0.70 and down > up:
        weekly_dir = 'DOWN'
    else:
        weekly_dir = 'RANGE'

    # A confirmed range breakout is a more specific current-state label than
    # generic UPTREND/UPTREND_PULLBACK.  Keep the classification and the BUY
    # route aligned: if the stock is being bought because it has just broken
    # out of its range, the UI should say that explicitly.
    bo = breakout_signal or {}
    # A detected breakout is a more specific current-state classification
    # than generic weekly UP/RANGE/UNKNOWN.  `confirmed` belongs to the BUY
    # decision; classification should already say レンジブレイク when the
    # price has actually broken the range and is still holding it, even if
    # volume/MA/continuation conditions are not all satisfied yet.
    # This prevents a real breakout from being hidden as 判定不能 or generic
    # 上昇トレンド.
    breakout_watch = bo.get('is_breakout') and bo.get('status') in ('レンジ抜け・再上昇', 'レンジ抜け候補')
    range_high = _f(bo.get('breakout_level'))
    range_trigger = _f(bo.get('breakout_trigger'))
    range_current = _f(bo.get('current_price'))
    range_distance = ((range_current / range_high) - 1) * 100 if range_current is not None and range_high not in (None, 0) else None
    # A stock may have a positive weekly bias while still consolidating below
    # a clear range ceiling.  Near the ceiling, the actionable state is
    # "breakout waiting", not an established uptrend BUY.
    # Being close to the current range ceiling is itself a more specific
    # state than a generic weekly-UP label.  Do not require breakout status
    # to be 'なし': a previous failed/weak breakout can still leave the stock
    # in a pre-breakout consolidation.
    near_breakout = (
        not breakout_watch
        and range_distance is not None
        and -3.0 <= range_distance < 0.5
    )
    if breakout_watch:
        state = 'RANGE_BREAKOUT'
        if bo.get('confirmed'):
            reason = 'レンジ上限を確認付きでブレイク中。現在の買いシグナルは通常の上昇トレンドではなく、レンジブレイク・再上昇型。'
        else:
            reason = 'レンジ上限を上抜けて維持中。20日MA・上昇継続・過熱度などの価格条件を確認中。出来高増加は信頼度の参考材料で、必須条件ではない。'
    elif near_breakout:
        state = 'RANGE_TRANSITION'
        reason = (f'レンジブレイク待ち。現在値は20日レンジ上限{range_high:.0f}円の{range_distance:+.1f}%で、明確な終値ブレイク目安は{range_trigger:.0f}円。'
                  '上昇トレンドBUYではなく、まずレンジ上限突破を確認する局面。')
    elif weekly_dir == 'UP':
        # Weekly UP by itself is not enough to call a stock an established
        # daily uptrend.  If price is still below the 75MA or the 25MA has not
        # established itself above the 75MA, treat it as a consolidation /
        # transition instead.  This prevents a base near a range ceiling from
        # being promoted to an 'uptrend BUY' merely by a short 5-day high.
        daily_uptrend_structure = (
            vs75 is not None and vs75 > 0
            and ma25_slope5 is not None and ma25_slope5 > 0
            and daily_ma25 is not None and daily_ma75 is not None and daily_ma25 > daily_ma75
        )
        if (vs20 is not None and vs20 < 0) or (ret5 is not None and ret5 < 0):
            state = 'UPTREND_PULLBACK'
            reason = '週足は上向き。日足は20日MA下/5日下落で押し目状態。'
        elif not daily_uptrend_structure:
            state = 'RANGE_TRANSITION'
            reason = '週足は上向きでも、日足では25日MA・75日MAの上昇構造が未完成。レンジ上限突破を優先確認する局面。'
        else:
            state = 'UPTREND'
            reason = '週足・日足とも上昇構造が確認できる。'
    elif weekly_dir == 'DOWN':
        stabilized = (ret1 is not None and ret1 > 0 and ret5 is not None and ret5 >= -5 and
                      ((ret20 is not None and ret20 < 0) or (vs20 is not None and vs20 > 0)))
        candle_confirmed = bool(candle_signal and candle_signal.get('status') == '大底反転サイン')
        # ローソク足の形が出ない底でも、週足ダウが下降トレンド中から
        # 転換していれば反転確認の代替として認める（直近4週以内の転換）。
        weekly_dow = (dow or {}).get('weekly') or {}
        dow_reversal_confirmed = (
            weekly_dow.get('prev_state') == '下降トレンド中'
            and weekly_dow.get('state') != '下降トレンド中'
            and weekly_dow.get('bars_since_transition') is not None
            and weekly_dow.get('bars_since_transition') <= 4
        )
        candle_confirmed = candle_confirmed or dow_reversal_confirmed
        if stabilized and candle_confirmed and vs20 is not None and vs20 >= 0:
            state = 'DOWNTREND_REVERSAL_CONFIRMED'
            reason = '週足は下向きだが、日足が20日MAを回復し、大底反転ローソク足も確認。反転確認済み。'
        elif stabilized:
            state = 'DOWNTREND_REVERSAL_WAIT'
            reason = '週足は下向きだが、日足に下げ止まり/反発の兆候。ローソク足・20日MAの反転確認待ち。'
        else:
            state = 'DOWNTREND_CONTINUED'
            reason = '週足・日足とも弱く、まだ反転条件が整っていない。'
    elif weekly_dir == 'RANGE':
        state = 'RANGE_TRANSITION'
        reason = '週足の方向が上昇/下降に決め切れない。レンジ・転換途中。'
    else:
        state = 'UNKNOWN'
        reason = '週足データが不足しており方向判定できない。'

    return {**wm, 'daily_vs20': round(vs20,2) if vs20 is not None else None,
            'daily_vs25': round(vs25,2) if vs25 is not None else None,
            'daily_vs75': round(vs75,2) if vs75 is not None else None,
            'daily_ma20_slope5': round(ma20_slope5,2) if ma20_slope5 is not None else None,
            'daily_ma25_slope5': round(ma25_slope5,2) if ma25_slope5 is not None else None,
            'daily_ma75_slope20': round(ma75_slope20,2) if ma75_slope20 is not None else None,
            'daily_ret1': round(ret1,2) if ret1 is not None else None,
            'daily_ret5': round(ret5,2) if ret5 is not None else None,
            'daily_ret10': round(ret10,2) if ret10 is not None else None,
            'daily_ret20': round(ret20,2) if ret20 is not None else None,
            'weekly_direction': weekly_dir, 'regime': state, 'regime_reason': reason}



def _buy_proximity(checks, signal, eligible=True):
    """Classify how close a non-BUY setup is to its own BUY conditions.

    This is deliberately not an ``N-1`` rule.  Conditions have different
    importance, and a setup is only called BUY接近 when at least 75% of the
    weighted conditions are satisfied.  Hard/structural conditions carry more
    weight than descriptive ones.
    """
    if signal == 'BUY_CANDIDATE':
        return 'BUY', 1.0
    if signal in ('AVOID', 'INSUFFICIENT') or not eligible or not checks:
        return ('AVOID' if signal == 'AVOID' else 'WATCH'), 0.0
    total = 0.0
    done = 0.0
    for c in checks:
        label = str(c.get('label') or '')
        # Structural entry conditions get double weight.
        weight = 2.0 if any(k in label for k in (
            '上昇トレンドの土台','週足上昇トレンド','レンジ高値','終値でブレイク',
            '25日MA付近','75日MA付近','大底反転サイン','20日MAを回復')) else 1.0
        total += weight
        if c.get('ok'):
            done += weight
    ratio = done / total if total else 0.0
    # Avoid labelling a setup "close" when only one easy condition happens to
    # be true.  The threshold is intentionally looser than an N-1 rule.
    stage = 'BUY接近' if ratio >= 0.75 and done >= 2.0 else 'WATCH'
    return stage, ratio


def _decision_result(signal, reason, missing, checks, signal_type, eligible=True, dow=None):
    # 週足・月足ともダウ下降トレンド中のBUYは長期トレンドへの逆行として警告する
    # （格下げはしない。理由文で見える化する）。
    if signal == 'BUY_CANDIDATE' and dow:
        if (dow.get('weekly') or {}).get('state') == '下降トレンド中' and (dow.get('monthly') or {}).get('state') == '下降トレンド中':
            reason += ' ⚠️ただし週足・月足ともダウ理論は下降トレンド中で、長期トレンドには逆行しています。'
    stage, proximity = _buy_proximity(checks, signal, eligible=eligible)
    return {
        'signal': signal,
        'signal_reason': reason,
        'missing_conditions': missing,
        'condition_checks': checks,
        'one_condition_away': False,
        'buy_stage': stage,
        'buy_proximity': round(proximity, 2),
        'signal_type': signal_type,
    }


def _dow_reversal_confirmed(stock):
    weekly_dow = ((stock.get('dow') or {}).get('weekly')) or {}
    return (
        weekly_dow.get('prev_state') == '下降トレンド中'
        and weekly_dow.get('state') != '下降トレンド中'
        and weekly_dow.get('bars_since_transition') is not None
        and weekly_dow.get('bars_since_transition') <= 4
    )


def decide(stock, regime):
    vs75 = _f(stock.get('vs75')); ret1 = _f(stock.get('change')); ret5 = _f(stock.get('ret5')); ret10 = _f(stock.get('ret10'))
    missing = []
    checks = []

    # 1) Range-breakout branch. This is intentionally separate from bottom
    # reversal: a stock can be a valid buy after breaking out of a base even
    # when it is nowhere near a bottom.
    bo = stock.get('breakout_signal') or {}
    if (bo.get('confirmed') or regime.get('regime') == 'RANGE_BREAKOUT') and regime.get('regime') not in ('UPTREND_PULLBACK',):
        # 過熱ゲート: 20日高値更新は上昇相場では日常的に起きるため、
        # RSI70以上・25日MA乖離10%超の「伸び切り」で買うと成績が崩れる
        # （2026-12-26検証: ブレイクBUYの20日後平均は現行-2.9%、
        # RSI70以上だけだと-6.5%、RSI70未満に限ると+1.7%）。
        # 週足・月足ともダウ下降中の逆行BUYも認めない。
        rsi = _f(stock.get('rsi14'))
        vs25 = _f(stock.get('vs25'))
        dow = stock.get('dow') or {}
        both_dow_down = ((dow.get('weekly') or {}).get('state') == '下降トレンド中'
                         and (dow.get('monthly') or {}).get('state') == '下降トレンド中')
        conds = [
            ('20日レンジ高値を突破', True, bo.get('breakout_level'), '直近20日レンジ高値を終値で突破'),
            ('現在も突破水準を維持', bool(bo.get('held')), bo.get('distance_from_breakout'), '突破水準を維持'),
            ('20日MAより上', bool(bo.get('ma20_ok')), stock.get('vs20'), '現在値>20日MA'),
            ('5日騰落率がプラス', bool(bo.get('trend_ok')), bo.get('ret5'), '5日騰落率>0%'),
            ('ブレイク水準から過熱していない', bool(bo.get('extension_ok')), bo.get('distance_from_breakout'), 'ブレイク水準から+5%以内'),
            ('RSIが過熱していない', rsi is not None and rsi < 70, rsi, 'RSI<70'),
            ('25日MA乖離が伸び切っていない', vs25 is not None and vs25 <= 10, vs25, '25日MA乖離<=+10%'),
            # 強候補ゲート（2027-01-01検証・ヘルシー承認）: 突破出来高
            # 1.5倍以上＋200日MA上。強候補20日後+6.39%（n=4）対
            # 弱い-1.39%（n=8）。弱いブレイクはWATCH格下げ。
            ('強候補条件（突破出来高1.5倍以上＋200日MA上）',
             _f(bo.get('breakout_volume_ratio')) is not None and _f(bo.get('breakout_volume_ratio')) >= 1.5
             and _f(stock.get('vs200')) is not None and _f(stock.get('vs200')) > 0,
             f"出来高{_f(bo.get('breakout_volume_ratio'))}倍 / 200日MA乖離{_f(stock.get('vs200'))}%",
             '突破出来高>=1.5倍 かつ 現在値>200日MA'),
            ('週足・月足ともダウ下降中でない', not both_dow_down,
             f"週:{(dow.get('weekly') or {}).get('state')} 月:{(dow.get('monthly') or {}).get('state')}",
             '長期トレンドへの逆行でないこと'),
        ]
        checks = [{'label':a,'ok':bool(b),'value':c,'rule':d} for a,b,c,d in conds]
        missing = [c['label'] for c in checks if not c['ok']]
        if not missing:
            signal='BUY_CANDIDATE'
            reason='レンジブレイク中・再上昇型（強候補）。レンジ高値突破、突破水準維持、20日MA上、5日騰落率プラス、ブレイク水準+5%以内、RSI70未満、25日MA乖離+10%以内、突破出来高1.5倍以上＋200日MA上、週月ダウ逆行でないことを確認。' + (f" 突破日の出来高は平均の{bo.get('breakout_volume_ratio'):.1f}倍。" if _f(bo.get('breakout_volume_ratio')) is not None else '')
        else:
            signal='WATCH'
            reason='レンジブレイク中だが、買い条件未達（ブレイク候補・WATCH）。強候補条件（突破出来高1.5倍以上＋200日MA上）を含む全条件を確認してからBUY候補。未達: ' + ' / '.join(missing)
        # 強候補の区別表示（表示のみ、BUY条件ではない）:
        # 突破出来高1.5倍以上＋200日MA上。
        bvr = _f(bo.get('breakout_volume_ratio'))
        vs200 = _f(stock.get('vs200'))
        if bvr is not None and bvr >= 1.5 and vs200 is not None and vs200 > 0:
            reason += f' ⭐強候補ブレイク（突破出来高{bvr:.1f}倍＋200日MA上・乖離{vs200:+.1f}%）。'
        elif signal == 'BUY_CANDIDATE':
            lacking = []
            if bvr is None or bvr < 1.5:
                lacking.append(f"突破出来高{bvr:.1f}倍" if bvr is not None else '突破出来高未確認')
            if vs200 is None or vs200 <= 0:
                lacking.append(f"200日MA乖離{vs200:+.1f}%" if vs200 is not None else '200日MA未確認')
            reason += ' 強候補条件（出来高1.5倍以上＋200日MA上）は未達（' + '、'.join(lacking) + '）。'
        candle=stock.get('candle_signal') or {}
        if candle.get('status') in ('大底反転サイン','反転サイン'):
            reason += f" 🕯️{candle.get('status')}"
        return _decision_result(signal, reason, missing, checks, 'RANGE_BREAKOUT', dow=stock.get('dow'))

    # 2) Very strict multi-timeframe bottom branch.
    # Weekly RSI<=30 is combined with either a monthly MACD golden cross or a
    # two-month improvement in the negative histogram toward zero.
    monthly_bottom = stock.get('monthly_rsi_bottom_signal') or {}
    if monthly_bottom.get('active'):
        checks = [
            {'label':'週足RSI30以下','ok':bool(monthly_bottom.get('weekly_rsi_ok')),'value':stock.get('rsi14_weekly'),'rule':'週足RSI(14)<=30'},
            {'label':'月足MACD転換','ok':True,'value':monthly_bottom.get('state'),'rule':'月足MACDがGC、またはGC手前でヒストグラムが2か月連続縮小'},
        ]
        signal='BUY_CANDIDATE'
        reason='厳格な大底候補サイン。週足RSI30以下に加え、月足MACDがゴールデンクロス、またはGC手前でMACDとシグナルの差（ヒストグラム）が2か月連続で縮小。通常の押し目BUYとは別系統の長期底打ち候補として扱う。'
        return _decision_result(signal, reason, [], checks, 'MONTHLY_BOTTOM', dow=stock.get('dow'))

    # 2) Dow-theory uptrend confirmation route. 大底からの上昇トレンド確定は
    # 安全な買い場候補。トレンド終了そのものは買いサインにしない（保有中なら
    # 売り検討の材料としてアイコン/詳細カードで表示する）。
    dow = stock.get('dow') or {}
    dow_route = None
    weekly_dow = dow.get('weekly') or {}
    monthly_dow = dow.get('monthly') or {}
    weekly_confirmed = (weekly_dow.get('state') == '上昇トレンド中'
                        and weekly_dow.get('bars_since_transition') is not None
                        and weekly_dow.get('bars_since_transition') <= 4)
    monthly_confirmed = (monthly_dow.get('state') == '上昇トレンド中'
                         and monthly_dow.get('bars_since_transition') is not None
                         and monthly_dow.get('bars_since_transition') <= 3)
    if weekly_confirmed or monthly_confirmed:
        vs20 = _f(regime.get('daily_vs20'))
        rsi = _f(stock.get('rsi14'))
        other_ok = (monthly_dow.get('state') != '下降トレンド中') if weekly_confirmed else (weekly_dow.get('state') != '下降トレンド中')
        other_label = '月足ダウが下降トレンド中でない' if weekly_confirmed else '週足ダウが下降トレンド中でない'
        other_value = monthly_dow.get('state') if weekly_confirmed else weekly_dow.get('state')
        event_label = (f"週足ダウ上昇トレンド確定（{weekly_dow.get('bars_since_transition')}週前）" if weekly_confirmed
                       else f"月足ダウ上昇トレンド確定（{monthly_dow.get('bars_since_transition')}か月前）")
        dow_checks = [
            {'label': 'ダウ上昇トレンド確定（直近）', 'ok': True, 'value': event_label, 'rule': '週足4週以内または月足3か月以内に上昇トレンド中へ転換'},
            {'label': other_label, 'ok': bool(other_ok), 'value': other_value, 'rule': '反対側の時間軸が下降トレンド中でないこと'},
            {'label': '20日MA回復（終値が20日MA以上）', 'ok': vs20 is not None and vs20 >= 0, 'value': vs20, 'rule': '20日MA乖離>=0%'},
            {'label': 'RSIが過熱していない', 'ok': rsi is not None and rsi < 70, 'value': rsi, 'rule': 'RSI<70'},
        ]
        dow_missing = [c['label'] for c in dow_checks if not c['ok']]
        if not dow_missing:
            dow_route = _decision_result(
                'BUY_CANDIDATE',
                f"ダウ理論の上昇トレンド確定型。{event_label}で、反対側の時間軸も下降トレンド中ではなく、日足は20日MA上、RSIも過熱していません。大底からの上昇確定を確認した買い候補。",
                [], dow_checks, 'DOW_UPTREND_CONFIRMED', dow=dow)
            return dow_route
        dow_route = _decision_result(
            'WATCH',
            f"ダウ理論の上昇トレンド確定直後（{event_label}）だが、買い条件未達。未達/確認待ち: " + ' / '.join(dow_missing),
            dow_missing, dow_checks, 'DOW_UPTREND_CONFIRMED', dow=dow)

    # 3) Bottom-reversal branch. Being positive on the day alone is NOT enough.
    if regime['regime'] in ('DOWNTREND_REVERSAL_WAIT','DOWNTREND_REVERSAL_CONFIRMED'):
        candle = stock.get('candle_signal') or {}
        vs20 = _f(regime.get('daily_vs20'))
        conds = [
            ('75日MAより5%以上下', vs75 is not None and vs75 <= -5, vs75, 'vs75<=-5%'),
            ('5日騰落率が-5%以上', ret5 is not None and ret5 >= -5, ret5, '5日騰落率>=-5%'),
            ('10日騰落率が-10%以上', ret10 is not None and ret10 >= -10, ret10, '10日騰落率>=-10%'),
            # BUYの最終ゲート。条件一覧に載せないと「3/3成立なのにBUY接近」の
            # 理由が見えなくなるため、未達条件として明示する。
            ('20日MA回復（終値が20日MA以上）', vs20 is not None and vs20 >= 0, vs20, '20日MA乖離>=0%'),
            ('大底反転確認（ローソク足／週足ダウ転換）',
             candle.get('status') == '大底反転サイン' or _dow_reversal_confirmed(stock),
             candle.get('status') if candle.get('status') == '大底反転サイン' else ('週足ダウ下降トレンド中から転換' if _dow_reversal_confirmed(stock) else (candle.get('status') or 'なし')),
             '大底反転サイン、または週足ダウが直近4週以内に下降トレンド中から転換'),
            # 構造確認ゲート（2027-01-01検証・ヘルシー承認、架空取引の
            # 手法B定義）: 安値切り上げ＋スイング高値上抜け。構造あり
            # 20日後+10.52%（n=3）対 なし-3.29%（n=10）。
            ('構造確認（安値切り上げ＋スイング高値上抜け）',
             bool((stock.get('structure') or {}).get('structure')),
             (f"安値切り上げ{'あり' if (stock.get('structure') or {}).get('higher_low') else 'なし'}"
              f"（{(stock.get('structure') or {}).get('prev_low')}→{(stock.get('structure') or {}).get('last_low')}）"
              f" / スイング高値{(stock.get('structure') or {}).get('swing_high')}上抜け"
              f"{'あり' if (stock.get('structure') or {}).get('swing_breakout') else 'なし'}"),
             '直近スイング安値が前回安値より切り上がり、終値が直近スイング高値を上抜けていること'),
        ]
        for label, ok, value, rule in conds:
            checks.append({'label': label, 'ok': bool(ok), 'value': value, 'rule': rule})
            if not ok: missing.append(label)
        if regime['regime'] == 'DOWNTREND_REVERSAL_CONFIRMED' and not missing:
            signal='BUY_CANDIDATE'; reason='下降トレンド中だが、20日MA回復・大底反転確認・構造確認（安値切り上げ＋スイング高値上抜け）を確認した暫定買い候補。'
        else:
            signal='WATCH'
            reason='下降トレンドの反転待ち。BUYにはしません。未達/確認待ち: ' + ' / '.join(missing)
    elif regime['regime'] == 'UPTREND_PULLBACK':
        # Pullback is NOT a breakout setup.  We deliberately moved the
        # primary entry reference from 20MA to the more commonly watched
        # Japanese 25MA.  A much deeper 75MA pullback is a second-stage setup
        # and needs a little more evidence because it can also mean trend damage.
        vs25 = _f(stock.get('vs25'))
        vs75 = _f(stock.get('vs75'))
        ret20 = _f(stock.get('ret20'))
        ma25_slope5 = _f(regime.get('daily_ma25_slope5'))
        ma75_slope20 = _f(regime.get('daily_ma75_slope20'))
        rsi = _f(stock.get('rsi14'))

        near_25ma = vs25 is not None and -4.0 <= vs25 <= 0.5
        actual_pullback = ret5 is not None and ret5 <= -3.0
        ma25_rising = ma25_slope5 is not None and ma25_slope5 > 0
        support = _pullback_support(stock.get('_rows') or [], stock.get('breakout_signal'))
        near_75ma = vs75 is not None and -5.0 <= vs75 <= 3.0
        deep_75ma = (near_75ma and
                     ret20 is not None and ret20 <= -5.0 and
                     ma75_slope20 is not None and ma75_slope20 > 0 and
                     not support.get('broken'))
        weekly_up = regime.get('weekly_direction') == 'UP'
        rsi_primary_ok = rsi is not None and rsi < 65
        rsi_deep_ok = rsi is not None and rsi < 55
        primary_ok = weekly_up and near_25ma and actual_pullback and ma25_rising and rsi_primary_ok
        deep_ok = weekly_up and deep_75ma and rsi_deep_ok
        checks = [
            {'label':'上昇トレンドの土台','ok':regime.get('weekly_direction')=='UP','value':regime.get('weekly_direction'),'rule':'週足方向=UP','group':'通常の25日MA押し目'},
            {'label':'25日MA付近まで調整','ok':near_25ma,'value':vs25,'rule':'25日MA乖離が-4%〜+0.5%','group':'通常の25日MA押し目'},
            {'label':'5日で3%以上調整','ok':actual_pullback,'value':ret5,'rule':'5日騰落率<=-3%','group':'通常の25日MA押し目'},
            {'label':'25日MAが上向き','ok':ma25_rising,'value':ma25_slope5,'rule':'25日MAの5日傾き>0%','group':'通常の25日MA押し目'},
            {'label':'RSIが過熱していない','ok':rsi_primary_ok,'value':rsi,'rule':'通常押し目はRSI<65','group':'通常の25日MA押し目'},
            {'label':'75日MA付近まで深押し','ok':deep_75ma,'value':vs75,'rule':'75日MAから-5%〜+3%、20日騰落<=-5%、75日MA上向き、節目割れなし','group':'深い75日MA押し目'},
            {'label':'直近の節目を維持','ok':not support.get('broken'),'value':support.get('level'),'rule':f"{support.get('kind') or '直近安値'}を終値で明確に割っていない" ,'group':'深い75日MA押し目'},
            {'label':'深押し時のRSI','ok':rsi_deep_ok,'value':rsi,'rule':'深い押し目はRSI<55','group':'深い75日MA押し目'},
        ]
        primary_missing = [c['label'] for c in checks[:5] if not c['ok']]
        deep_missing = [c['label'] for c in checks[5:] if not c['ok']]
        if primary_ok:
            missing=[]
            signal='BUY_CANDIDATE'
            reason='上昇押し目の通常ルート。週足が上昇方向で、25日MA付近、5日で3%以上調整、25日MA上向き、RSI65未満の5条件がすべて成立。当日の値動きはBUY条件に使わない。'
        elif deep_ok:
            missing=[]
            signal='BUY_CANDIDATE'
            reason='上昇押し目の深押しルート。25日MAの乖離下限は適用せず、75日MA付近までの調整を第2押し目として判定。週足上昇、20日で5%以上下落、75日MA上向き、直近の節目を維持、RSI55未満を確認。節目を明確に割る場合は反転ではなくトレンド傷みを優先警戒。'
        elif near_25ma or deep_75ma:
            missing = primary_missing if near_25ma else deep_missing
            signal='WATCH'
            reason='押し目ゾーンには入っているがBUY条件未達。通常ルートは5条件、深押しルートは3条件をすべて確認してからBUY候補にします。当日の値動きだけではBUYにしません。'
        else:
            missing = primary_missing
            signal='WATCH'
            reason='上昇トレンドだが現在は押し目BUY水準ではない。20日MAだけでBUYにせず、まず25日MAを第1の押し目目安、75日MAを第2の深い押し目目安として待つ。'
    elif regime['regime'] == 'UPTREND':
        # Established uptrend: do not turn every strong stock into BUY.
        # Require a fresh 5-session high with expanding volume while the
        # medium-term trend remains healthy.
        vs25 = _f(stock.get('vs25'))
        ma25_slope5 = _f(regime.get('daily_ma25_slope5'))
        rsi = _f(stock.get('rsi14'))
        weekly_up = regime.get('weekly_direction') == 'UP'
        above_25 = vs25 is not None and vs25 > 0
        ma25_rising = ma25_slope5 is not None and ma25_slope5 > 0
        momentum = bool(stock.get('breakout5_prev'))
        volume_ok = _f(stock.get('volume_ratio')) is not None and _f(stock.get('volume_ratio')) >= 1.2
        rsi_ok = rsi is not None and 50 <= rsi < 70
        checks=[
            {'label':'週足上昇トレンド','ok':weekly_up,'value':regime.get('weekly_direction'),'rule':'週足方向=UP'},
            {'label':'25日MAより上','ok':above_25,'value':vs25,'rule':'25日MA乖離>0%'},
            {'label':'25日MAが上向き','ok':ma25_rising,'value':ma25_slope5,'rule':'25日MAの5日傾き>0%'},
            {'label':'直近5営業日高値を更新','ok':momentum,'value':stock.get('high5_prev'),'rule':'現在終値>直前5営業日の高値'},
            {'label':'出来高が平均超','ok':volume_ok,'value':stock.get('volume_ratio'),'rule':'当日出来高÷直前20日平均>=1.2倍'},
            {'label':'RSIが健全な上昇域','ok':rsi_ok,'value':rsi,'rule':'RSI50以上70未満'},
        ]
        missing=[c['label'] for c in checks if not c['ok']]
        if not missing:
            signal='BUY_CANDIDATE'
            reason='上昇トレンドの再上昇型。週足上昇、25日MA上・上向き、直近5営業日高値更新、出来高1.2倍以上、RSI50〜70の6条件が成立。'
        else:
            signal='WATCH'
            reason='上昇トレンド継続中。ただし追いかけ買いはせず、再上昇の6条件（週足上昇・25日MA上・25日MA上向き・5日高値更新・出来高1.2倍・RSI50〜70）が揃うまでWATCH。押し目になれば「上昇押し目」へ分類。'
    elif regime['regime'] == 'RANGE_TRANSITION':
        signal='WATCH'
        current = _f(bo.get('current_price'))
        level = _f(bo.get('breakout_level'))
        trigger = _f(bo.get('breakout_trigger'))
        distance = ((current / level) - 1) * 100 if current is not None and level not in (None, 0) else None
        if current is not None and level is not None and trigger is not None:
            reason = (f'レンジブレイク待ち。現在値{current:.0f}円 / 20日レンジ上限{level:.0f}円 / 明確な終値ブレイク目安{trigger:.0f}円。'
                      f'現在はレンジ上限まで{distance:+.1f}%。まず終値でブレイク目安を超え、その後に突破水準維持・20日MA上・5日騰落プラスを確認する。出来高増加は信頼度をみる参考材料で、必須条件ではない。')
        else:
            reason='レンジ・転換監視。終値での上限ブレイクと突破水準維持などの価格条件を確認する。出来高増加は参考材料で、必須条件ではない。'
        checks=[
            {'label':'レンジ上限に接近','ok':distance is not None and distance >= -3.0,'value':distance,'rule':'20日レンジ上限から-3.0%以上'},
            {'label':'終値でブレイク目安を超える','ok':False,'value':trigger,'rule':f'終値{trigger:.0f}円以上' if trigger is not None else 'レンジ上限+0.5%を終値突破'},
            {'label':'突破水準を維持','ok':False,'value':bo.get('held'),'rule':'ブレイク後もレンジ上限以上を維持'},
        ]
        missing=[c['label'] for c in checks if not c['ok']]
    elif regime['regime'] == 'DOWNTREND_CONTINUED':
        candle = stock.get('candle_signal') or {}
        weekly_rsi = _f(stock.get('rsi14_weekly'))
        vs20 = _f(regime.get('daily_vs20'))
        stabilized = ret1 is not None and ret1 > 0 and ret5 is not None and ret5 >= -5 and ((ret10 is not None and ret10 < 0) or (vs20 is not None and vs20 > 0))
        ma20_recovered = vs20 is not None and vs20 >= 0
        candle_ok = candle.get('status') == '大底反転サイン'
        rsi_rebound = weekly_rsi is not None and weekly_rsi <= 35
        checks=[
            {'label':'日足が下げ止まり','ok':stabilized,'value':ret1,'rule':'当日プラス・5日騰落>=-5%・10日下落または20日MA上'},
            {'label':'20日MAを回復','ok':ma20_recovered,'value':vs20,'rule':'20日MA乖離>=0%'},
            {'label':'大底反転サイン','ok':candle_ok,'value':candle.get('status'),'rule':'大底反転サインを確認'},
            {'label':'週足RSIが売られ過ぎ域','ok':rsi_rebound,'value':weekly_rsi,'rule':'週足RSI<=35'},
        ]
        signal='AVOID'
        reason='下降継続のため現時点では買い回避。BUY候補にするには、下げ止まり→20日MA回復→大底反転サイン→週足RSI35以下の確認が必要。'
        missing=[c['label'] for c in checks if not c['ok']]
    else:
        signal='INSUFFICIENT'; reason='データ不足。'

    # ダウ上昇確定直後で通常ルートがWATCHなら、ダウ条件の未達表示を優先する。
    if signal == 'WATCH' and dow_route is not None:
        return dow_route
    candle=stock.get('candle_signal') or {}
    if candle.get('status') in ('大底反転サイン','反転サイン'):
        reason += f" 🕯️{candle.get('status')}：{candle.get('reason','')}"
    if bo.get('status') in ('レンジ抜け候補','ブレイク失敗警戒'):
        reason += f" 📈{bo.get('status')}：{bo.get('reason','')}"
    signal_type = {
        'DOWNTREND_REVERSAL_WAIT':'BOTTOM_REVERSAL',
        'DOWNTREND_REVERSAL_CONFIRMED':'BOTTOM_REVERSAL',
        'UPTREND_PULLBACK':'UPTREND_PULLBACK',
        'RANGE_BREAKOUT':'RANGE_BREAKOUT',
        'UPTREND':'UPTREND',
        'RANGE_TRANSITION':'RANGE_TRANSITION',
        'DOWNTREND_CONTINUED':'DOWNTREND_CONTINUED',
    }.get(regime.get('regime'), 'UNKNOWN')
    return _decision_result(signal, reason, missing, checks, signal_type, eligible=regime.get('regime') not in ('DOWNTREND_CONTINUED', 'INSUFFICIENT'), dow=stock.get('dow'))
