import os
os.environ.setdefault('IRBANK_API_KEY', 'offline-test-token')
from datetime import date, timedelta
from regime_model_v2 import classify_regime, _weekly_closes
from calc import calc
import update_data as ud


def rows_from_closes(closes):
    today = date(2026, 10, 2)
    rows = []
    for i, close in enumerate(closes):
        d = today - timedelta(days=i)
        rows.append({'date': d.isoformat(), 'close': close, 'adj_close': close,
                     'high': close + 1, 'low': close - 1, 'volume': 1000})
    return rows


def test_established_uptrend_is_not_demoted_by_stale_breakout_level():
    # Strong established daily/weekly uptrend. The breakout object deliberately
    # contains a nearby historical level to reproduce the failure mode fixed on
    # 2026-10-04. It must remain UPTREND, not RANGE_TRANSITION.
    rows = rows_from_closes([200 - i * 0.5 for i in range(420)])
    regime = classify_regime(rows, breakout_signal={
        'status': 'なし', 'is_breakout': False,
        'breakout_level': 198, 'breakout_trigger': 199,
        'current_price': 200,
    })
    assert regime['weekly_direction'] == 'UP'
    assert regime['regime'] == 'UPTREND', regime


def test_current_range_setup_is_range_transition():
    # A compact current range close to its current ceiling with an incomplete
    # daily trend structure must be treated as breakout waiting.
    closes = []
    for i in range(420):
        if i < 20:
            c = 100 - i * 0.03
        elif i < 100:
            c = 99.4 + (i - 20) * 0.05
        else:
            c = 110 + (i - 100) * 0.2
        closes.append(c)
    rows = rows_from_closes(closes)
    regime = classify_regime(rows, breakout_signal={
        'status': 'なし', 'is_breakout': False,
        'breakout_level': 101, 'breakout_trigger': 101.5,
        'current_price': 100,
    })
    assert regime['regime'] == 'RANGE_TRANSITION', regime


def test_weekly_closes_implementations_agree():
    # Characteristic test (Phase A safety net): on a tidy newest-first series,
    # update_data.weekly_closes (floats) and regime_model_v2._weekly_closes
    # ({date, close}) must select the same close for every ISO week.
    rows = rows_from_closes([300 - i * 0.7 for i in range(180)])
    from_update_data = ud.weekly_closes(rows)
    from_regime = [x['close'] for x in _weekly_closes(rows)]
    assert from_update_data == from_regime, (from_update_data[:5], from_regime[:5])


def test_structure_confirmation_uses_recent_chronological_bars():
    # Regression (2027-01-01): calc() rows are newest-first, but the
    # structure gate was validated on chronological daily bars. Passing
    # rows as-is made it read the oldest bars (swing values from years
    # ago) and demoted a name that had structure confirmation.
    # Chronological closes: old high-priced history, then a bottom at
    # 100, rebound to 130, higher low at 110, breakout to 135.
    closes = []
    closes += [300 - i * 2.5 for i in range(40)]          # 300 -> 202.5
    closes += [200 - i * 5 for i in range(21)]            # 200 -> 100
    closes += [103 + i * 3 for i in range(10)]            # 103 -> 130
    closes += [128 - i * 2 for i in range(10)]            # 128 -> 110
    closes += [112 + i * 1.3 for i in range(19)]          # 112 -> 135.4
    rows = []
    today = date(2026, 12, 30)
    for i, close in enumerate(reversed(closes)):
        d = today - timedelta(days=i)
        rows.append({'date': d.isoformat(), 'open': close, 'close': close,
                     'adj_close': close, 'high': close + 1, 'low': close - 1,
                     'volume': 1000})
    stock = calc(rows)
    st = stock['structure']
    assert st['structure'] is True, st
    assert st['higher_low'] is True, st
    assert st['swing_breakout'] is True, st
    # Swing values must come from the recent bottom, not the old
    # 300-yen history at the start of the series.
    assert st['swing_high'] < 140, st
    assert st['last_low'] > st['prev_low'], st


if __name__ == '__main__':
    test_established_uptrend_is_not_demoted_by_stale_breakout_level()
    test_current_range_setup_is_range_transition()
    test_weekly_closes_implementations_agree()
    test_structure_confirmation_uses_recent_chronological_bars()
    print('REGIME CLASSIFICATION REGRESSION OK')
