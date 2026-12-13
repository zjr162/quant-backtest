# Appended to V0 by prepare_v0.py. Platform APIs are supplied by JoinQuant.
import json
from datetime import datetime
from math import isfinite


ref_v0_initialize = initialize
ref_v0_update = iUpdate
ref_v0_trader = iTrader
ref_v0_report = iReport


def ref_scalar(value):
    if hasattr(value, 'item'):
        value = value.item()
    if isinstance(value, float):
        return value if isfinite(value) else None
    if value is None or isinstance(value, (str, bool, int)):
        return value
    return str(value)


def ref_fields(obj, names):
    return {name: ref_scalar(getattr(obj, name, None)) for name in names.split()}


def ref_account(context):
    pf = context.portfolio
    result = ref_fields(pf, 'total_value available_cash locked_cash positions_value returns')
    result['positions'] = {
        code: ref_fields(pos, 'total_amount closeable_amount price value avg_cost')
        for code, pos in pf.positions.items() if pos.total_amount > 0
    }
    return result


def ref_write(record, append=True):
    line = json.dumps(record, allow_nan=False, separators=(',', ':'))
    write_file(g.ref_filename, line + '\n', append=append)


def initialize(context):
    ref_v0_initialize(context)
    params = context.run_params
    dates = [str(d)[:10] for d in get_trade_days(start_date=params.start_date, end_date=params.end_date)]
    g.ref_dates = dates
    g.ref_started = False
    g.ref_count = 0
    g.ref_filename = 'jq_v0_%s_%s_%s.jsonl' % (
        dates[0], dates[-1], datetime.now().strftime('%Y%m%d%H%M%S%f'))
    # V0's own scheduler clears existing registrations before registering its three callbacks.
    after_code_changed(context)
    log.info('JQREF FILE %s' % g.ref_filename)


def ref_save_universe(listed_codes, non_st_codes):
    # Capture the actual pre-open listing and ST filter used by V0.
    eligible = set(non_st_codes)
    g.ref_day['universe'] = [[s, s not in eligible, None, None] for s in listed_codes]


def iUpdate(context):
    if not g.ref_started:
        ref_write(dict(type='run', schema_version=1, source_sha256=REF_SOURCE_SHA256,
                       run_params=ref_fields(context.run_params, 'start_date end_date frequency type'),
                       initial_account=ref_account(context), initial_account_at=str(context.current_dt),
                       expected_days=g.ref_dates, universe_columns=[
                           'code', 'is_st_before_open', 'previous_market_cap', 'previous_pb_ratio']),
                  append=False)
        g.ref_started = True
    g.ref_day = dict(type='day', date=str(context.current_dt.date()),
                     previous_trade_date=str(context.previous_date),
                     selection_at=str(context.current_dt), trade_at=None, requests=[])
    ref_v0_update(context)
    g.ref_day['candidates'] = list(g.choice)
    g.ref_day['sizing_account_value'] = ref_scalar(g.open_value)
    g.ref_day['target_position_value'] = ref_scalar(g.position_size)


def ref_submit(context, operation, method, security, target, style):
    entry = dict(operation=operation, security=security, target=ref_scalar(target),
                 style=str(style), time=str(context.current_dt),
                 cash_before=ref_scalar(context.portfolio.available_cash))
    g.ref_day['requests'].append(entry)
    result = method(security, target, style)
    entry['returned_order'] = result is not None
    entry['result'] = ref_fields(result, 'order_id status amount filled') if result is not None else None
    entry['cash_after'] = ref_scalar(context.portfolio.available_cash)
    return result


def iTrader(context):
    day = g.ref_day
    day['trade_at'] = str(context.current_dt)
    day['before_trade'] = ref_account(context)
    quotes = get_current_data()
    codes = sorted(set(day['candidates']).union(day['before_trade']['positions']))
    day['decision_quotes'] = {
        code: ref_fields(quotes[code], 'last_price high_limit low_limit paused is_st') for code in codes
    }
    ref_v0_trader(context)


def ref_order_book(book, names):
    rows = []
    for key, obj in book.items():
        row = ref_fields(obj, names)
        row['book_key'] = str(key)
        rows.append(row)
    return rows


def ref_add_valuations(context, universe):
    # Independent input for a local re-ranking. This read happens after trading.
    q = query(valuation.code, valuation.market_cap, valuation.pb_ratio).filter(
        valuation.code.in_([row[0] for row in universe]))
    frame = get_fundamentals(q, date=context.previous_date)
    if frame.empty:
        raise ValueError('No previous-day valuations returned')
    values = {r.code: [ref_scalar(r.market_cap), ref_scalar(r.pb_ratio)] for r in frame.itertuples()}
    for row in universe:
        if row[0] in values:
            row[2:] = values[row[0]]


def ref_bars(context, codes):
    day = context.current_dt.date()
    frame = get_price(codes, start_date=day, end_date=day, frequency='daily', fq=None,
                      skip_paused=False, panel=False, fields=['open', 'high', 'low', 'close', 'volume', 'money'])
    if frame.empty or not {'time', 'code', 'open', 'close'}.issubset(frame.columns):
        raise ValueError('Missing daily quote rows or columns')
    return [ref_fields(r, 'time code open high low close volume money') for r in frame.itertuples()]


def iReport(context):
    ref_v0_report(context)
    day = g.ref_day
    day['close_at'] = str(context.current_dt)
    day['close_account'] = ref_account(context)
    day['orders'] = ref_order_book(get_orders(),
        'order_id security add_time is_buy side action status amount filled price commission tax')
    day['trades'] = ref_order_book(get_trades(),
        'trade_id order_id security time amount price commission tax')
    codes = sorted(set(day['candidates']).union(day.get('decision_quotes', {}), day['close_account']['positions']))
    # Preserve the primary account trace if an extra market-data query is unavailable.
    day['input_errors'] = {}
    try:
        ref_add_valuations(context, day['universe'])
    except Exception as exc:
        day['input_errors']['universe'] = str(exc)
    try:
        day['daily_bars'] = ref_bars(context, codes) if codes else []
    except Exception as exc:
        day['input_errors']['daily_bars'] = str(exc)
    ref_write(day)
    g.ref_count += 1
    log.info('JQREF %s trade_at=%s requests=%d trades=%d data_errors=%s' % (
        day['date'], day['trade_at'], len(day['requests']), len(day['trades']), day['input_errors']))
    if day['date'] == g.ref_dates[-1]:
        ref_write(dict(type='end', days_written=g.ref_count, last_day=day['date']))
        log.info('JQREF END days=%d file=%s' % (g.ref_count, g.ref_filename))
