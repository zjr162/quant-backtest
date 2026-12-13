"""在聚宽研究 Python 3 笔记本中整段运行。仅读取行情，不读取策略或账户。"""
import datetime as dt
import gzip
import json
import math
from itertools import groupby

import pandas as pd
from jqdata import (get_all_securities, get_extras, get_fundamentals, get_price,
                    get_trade_days, query, valuation)


def numeric(value):
    return None if pd.isna(value) else float(value)


def flag(value, code):
    if pd.isna(value) or value not in (0, 1):
        raise ValueError("未知状态 %s" % code)
    return bool(value)


def universe_on(day, previous):
    codes = sorted(get_all_securities('stock', previous).index)
    st = get_extras('is_st', codes, start_date=day, end_date=day, df=True)
    if len(st) != 1 or str(st.index[0])[:10] != str(day):
        raise ValueError("ST 日期不符 %s" % day)
    values = {}
    for offset in range(0, len(codes), 1500):
        batch = codes[offset:offset+1500]
        q = query(valuation.code, valuation.market_cap, valuation.pb_ratio).filter(valuation.code.in_(batch))
        for r in get_fundamentals(q, date=previous).itertuples():
            if r.code in values:
                raise ValueError("估值重复 %s" % r.code)
            values[r.code] = (numeric(r.market_cap), numeric(r.pb_ratio))
    rows = [[s, flag(st.iloc[0][s], s)] + list(values.get(s, (None, None))) for s in codes]
    eligible = sorted((cap, s) for s, is_st, cap, pb in rows
                      if not is_st and cap is not None and pb is not None and pb > 0)
    if len(eligible) < 120:
        raise ValueError("可选证券不足 120 只 %s" % day)
    return rows, {s for cap, s in eligible if cap <= eligible[119][0]}


def quotes_on(day, codes):
    start = str(day) + ' 09:31:00'
    end = str(day) + ' 09:35:00'
    daily = get_price(codes, start_date=day, end_date=day, frequency='daily', fq=None,
                      skip_paused=False, panel=False, fields=['paused', 'low_limit', 'high_limit', 'close'])
    if daily.code.duplicated().any() or set(daily.code) != set(codes) or not all(
            str(t)[:10] == str(day) for t in daily.time):
        raise ValueError("日行情缺失、重复或日期不符 %s" % day)
    live = sorted(r.code for r in daily.itertuples() if not flag(r.paused, r.code))
    bars = {}
    for offset in range(0, len(live), 500):
        frame = get_price(live[offset:offset+500], start_date=start, end_date=end, frequency='1m',
                          fq=None, skip_paused=False, panel=False, fields=['close', 'volume'])
        for r in frame.itertuples():
            if not math.isfinite(r.volume) or r.volume < 0 or int(r.volume) != r.volume:
                raise ValueError("成交量无效 %s %s" % (r.time, r.code))
            bars.setdefault(r.code, []).append([str(r.time), numeric(r.close), int(r.volume)])
    return [[r.code, bool(r.paused), numeric(r.low_limit), numeric(r.high_limit), numeric(r.close),
             sorted(bars.get(r.code, []))] for r in daily.itertuples()]


def export_part(days, previous, covered, full_market):
    path = 'jq_market_%s_%s_%s.jsonl.gz' % (days[0], days[-1], dt.datetime.now().strftime('%Y%m%d%H%M%S%f'))
    with gzip.open(path, 'xt', encoding='utf-8') as output:
        def emit(obj):
            output.write(json.dumps(obj, allow_nan=False, separators=(',', ':')) + '\n')
        emit(dict(schema='jq-market-1', sessions=list(map(str, days)), previous=str(previous),
                  coverage='listed' if full_market else 'cumulative_top120_with_ties'))
        for day in days:
            rows, pool = universe_on(day, previous)
            if full_market:
                # Use the previous session's listing, just like the strategy.
                codes = [row[0] for row in rows]
            else:
                covered.update(pool)
                codes = sorted(covered)
            quotes = []
            for offset in range(0, len(codes), 500):
                quotes.extend(quotes_on(day, codes[offset:offset+500]))
            emit(dict(day=str(day), previous=str(previous), universe=rows, quotes=quotes))
            print(day, len(rows), len(quotes))
            previous = day
        emit(dict(complete=len(days)))
    print(path)
    from IPython.display import FileLink, display
    display(FileLink(path))
    return path


def export_market(start, end, full_market=False, monthly=False):
    days = list(get_trade_days(start_date=start, end_date=end))
    if not days:
        raise ValueError("所选区间没有交易日")
    prior = list(get_trade_days(end_date=days[0], count=2))
    if len(prior) != 2 or prior[-1] != days[0]:
        raise ValueError("无法确认首日前一交易日")
    previous = prior[0]
    covered = set()
    paths = []
    for _, block in groupby(days, key=lambda d: str(d)[:7] if monthly else 'all'):
        sessions = list(block)
        paths.append(export_part(sessions, previous, covered, full_market))
        previous = sessions[-1]
    return paths


export_market('2012-01-04', '2012-01-13')
