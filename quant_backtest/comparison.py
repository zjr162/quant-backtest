"""Compare persisted local runs in trading order. Never align by row number across calendars."""
from collections import Counter
from decimal import Decimal
from itertools import zip_longest
import json

import duckdb

from .v0_market import digest


STAGES = {
    "rank": ("candidates",),
    "opening": ("dividends", "opening_shares", "opening_sellable", "opening_cost",
                "starting_cash", "target_position_value"),
    "orders": ("blocked_exits", "requests", "skipped_trims"),
    "fills": ("fills",),
    "positions": ("positions",),
    "account": ("positions_value", "available_cash", "total_value"),
}
ORDER_FIELDS = ("security", "signal_date", "operation", "target", "protection", "cash_before",
                "requested", "filled", "price", "fee", "status", "cash_after")
MONEY = {"total_value", "positions_value", "available_cash", "starting_cash", "target_position_value",
         "target", "protection", "cash_before", "price", "fee", "fees", "cash_after",
         "avg_cost", "value", "opening_cost", "initial_cash", "cash", "opening_mark", "valuation_change"}
SYMBOL_MAPS = {"dividends", "opening_shares", "opening_sellable", "opening_cost", "blocked_exits", "positions"}


def equal(a, b, field):
    if field in MONEY and a is not None and b is not None:
        return Decimal(str(a)) == Decimal(str(b))
    return a == b


def changes(field, a, b, **context):
    if a == b:
        return
    if isinstance(a, list) and isinstance(b, list):
        for i, (left, right) in enumerate(zip_longest(a, b), 1):
            if field in ("requests", "fills"):
                codes = [(order or {}).get("security") for order in (left, right)]
            else:
                codes = [left, right]
            yield from changes(field, left, right, ordinal=i, left_code=codes[0], right_code=codes[1])
    elif isinstance(a, dict) and isinstance(b, dict):
        if field in SYMBOL_MAPS and "left_code" not in context:
            for symbol in sorted(a.keys() | b.keys()):
                yield from changes(field, a.get(symbol), b.get(symbol), left_code=symbol, right_code=symbol)
        else:
            keys = a.keys() | b.keys()
            ordered = [k for k in ORDER_FIELDS if k in keys] if field in ("requests", "fills") else []
            for k in ordered + sorted(keys - set(ordered)):
                yield from changes(k, a.get(k), b.get(k), **context)
    elif not equal(a, b, field):
        yield dict(field=field, left=a, right=b, **context)


def parameters(run):
    summary = run["summary"]
    hashes = summary.get("sha256", summary.get("snapshot", {}).get("sha256", {}))
    return dict(sample=run["sample"], initial_cash=summary["initial_cash"], fast=run.get("fast"),
                slow=run.get("slow"), pool=run.get("pool"), **hashes)


def market_evidence(run, market, pairs):
    """Load only point-in-time evidence for the saved run's first differences."""
    manifest = market / "manifest.json"
    if digest(manifest) != run["summary"]["sha256"]["manifest"]:
        raise ValueError("行情版本已变更")
    spec = json.loads(manifest.read_bytes())
    dates = {row["date"]: row for row in run["days"]}
    with duckdb.connect() as db:
        for name in ("valuations", "market"):
            path = market / (name + ".parquet")
            if digest(path) != spec["sha256"][path.name]:
                raise ValueError("行情文件校验失败")
            db.read_parquet(str(path)).create_view(name)
        rows = []
        for day, code in sorted(pairs):
            row = dates[day]
            candidates = row["candidates"]
            quote = db.execute("""
                SELECT v.previous_day, v.is_st, v.market_cap, v.pb, m.paused, m.last_price,
                       m.low_limit, m.high_limit, m.opening_volume, m.close
                FROM valuations v FULL JOIN market m USING(day, code)
                WHERE day = ? AND code = ?
            """, [day, code]).fetchone()
            values = dict(zip([c[0] for c in db.description], quote)) if quote else {}
            rows.append(dict(date=day, code=code, quote=values,
                             rank=candidates.index(code)+1 if code in candidates else None,
                             blocked_exit=row["blocked_exits"].get(code),
                             skipped_trim=code in row["skipped_trims"],
                             requests=[o for o in row["requests"] if o["security"] == code],
                             opening_shares=row["opening_shares"].get(code, 0),
                             closing_shares=row["positions"].get(code, {}).get("total_amount", 0)))
        return rows


def execution_fields(row):
    return [{k: order.get(k) for k in ("security", "filled", "price", "fee")}
            for order in row["requests"] if order["filled"]]


def compare_runs(left, right):
    if (left["sample"] == "demo") != (right["sample"] == "demo"):
        raise ValueError("合成双均线与真实 V0 不能直接比较")
    dates = [row["date"] for row in left["days"]]
    if not dates or dates != sorted(set(dates)) or dates != [row["date"] for row in right["days"]]:
        raise ValueError("两次运行的交易日不一致，请选择完全相同的交易区间")
    for run in (left, right):
        summary = run["summary"]
        if (dates[0], dates[-1], len(dates)) != (summary["start"], summary["end"], summary["days"]):
            raise ValueError("账本日历与运行摘要不符")
    lparams, rparams = parameters(left), parameters(right)
    settings = [dict(field=k, left=lparams.get(k), right=rparams.get(k))
                for k in sorted(lparams.keys() | rparams.keys()) if not equal(lparams.get(k), rparams.get(k), k)]
    first, counts = {}, Counter()
    differing_days = 0
    largest = Decimal(0)
    for a, b in zip(left["days"], right["days"], strict=True):
        delta = Decimal(str(b["total_value"])) - Decimal(str(a["total_value"]))
        largest = max(largest, abs(delta))
        changed = False
        for stage, fields in STAGES.items():
            for field in fields:
                pair = (execution_fields(a), execution_fields(b)) if field == "fills" else (a.get(field), b.get(field))
                for diff in changes(field, *pair):
                    changed = True
                    counts[stage] += 1
                    first.setdefault(stage, dict(date=a["date"], stage=stage, closing_delta=delta, **diff))
        differing_days += changed
    return dict(left=left["id"], right=right["id"], days=len(dates), parameters=settings,
                first=list(first.values()), counts=counts, differing_days=differing_days,
                max_abs_delta=largest, final_delta=delta)
