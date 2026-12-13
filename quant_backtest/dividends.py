"""Prepare cash and stock distributions without using reference portfolio balances."""
import csv
from datetime import date
import json
from pathlib import Path
import re

from .data import publish_directory
from .reference import reference_records
from .v0_replay import number


def provider_code(symbol):
    if not re.fullmatch(r"[0-9]{6}\.(XSHE|XSHG)", symbol):
        raise ValueError(f"Unsupported symbol: {symbol}")
    return ("sz." if symbol.endswith("XSHE") else "sh.") + symbol[:6]


def fetch_events(code, start, end):
    from .baostock_source import baostock, records

    for year in range(int(start[:4]), int(end[:4]) + 1):
        response = baostock.query_dividend_data(code, str(year), "operate")
        for event in records(response, f"dividend {code} {year}"):
            day = event["dividOperateDate"]
            if start <= day <= end:
                bars = baostock.query_history_k_data_plus(
                    code, "date,preclose,close,tradestatus", start_date=day, end_date=day,
                    frequency="d", adjustflag="3")
                event["bars"] = list(records(bars, f"ex-date {code} {day}"))
            yield event


def action_row(event, symbol, ratio, previous):
    day = event["dividOperateDate"]
    if event["code"] != provider_code(symbol):
        raise ValueError(f"Unexpected BaoStock code for {symbol} on {day}")
    row = dict(date=day, symbol=symbol, source="BaoStock", announced=event["dividPlanDate"],
               gross=event["dividCashPsBeforeTax"], net_ratio=ratio)
    bonus = number(event["dividStocksPs"] or 0, "bonus shares")
    conversion = number(event["dividReserveToStockPs"] or 0, "capitalization shares")
    if min(bonus, conversion) < 0:
        raise ValueError(f"Negative distribution on {day} for {symbol}")
    row.update(bonus_per_share=bonus, conversion_per_share=conversion,
               listing_date=event.get("dividStockMarketDate", ""))
    if bonus + conversion and row["listing_date"] != day:
        return dict(row, unsupported="missing or deferred share listing")
    if not row["gross"] and bonus + conversion and not event["dividPayDate"]:
        row["gross"] = "0"
    gross = number(row["gross"], "gross dividend")
    if (gross and event["dividPayDate"] != day) or event["dividRegistDate"] != previous:
        return dict(row, unsupported="nonstandard record or payment date")
    if not row["announced"] or date.fromisoformat(row["announced"]) >= date.fromisoformat(day):
        return dict(row, unsupported="unverified announcement time")
    bars = event.get("bars", [])
    if len(bars) != 1 or bars[0]["date"] != day:
        raise ValueError(f"Missing ex-date bar for {symbol} on {day}")
    price = number(bars[0]["preclose"], "ex-dividend reference")
    if gross < 0 or price <= 0:
        raise ValueError(f"Invalid dividend data for {symbol} on {day}")
    return dict(row, net_per_share=gross * ratio, reference_price=price)


def prepare_dividends(trace: Path, out: Path, ratio, raw: Path | None = None):
    ratio = number(ratio, "net ratio")
    if not 0 <= ratio <= 1:
        raise ValueError("Net ratio must be in [0, 1]")
    symbols = set()
    previous = {}
    for record in reference_records(trace):
        if record["type"] == "day":
            symbols.update(record["candidates"])
            symbols.update(record["decision_quotes"])
            previous[record["date"]] = record["previous_trade_date"]
    if not previous or not symbols:
        raise ValueError("Expected a nonempty V0 window")
    start, end = min(previous), max(previous)
    rows = {}
    with publish_directory(out) as stage:
        if raw is None:
            from .baostock_source import baostock, check_response
            (stage / "raw").mkdir()
            check_response(baostock.login(), "login")
        try:
            for symbol in sorted(symbols):
                code = provider_code(symbol)
                if raw is None:
                    events = list(fetch_events(code, start, end))
                    (stage / "raw" / f"{symbol}.json").write_text(json.dumps(events), encoding="utf-8")
                else:
                    events = json.loads((raw / f"{symbol}.json").read_text(encoding="utf-8"))
                for event in events:
                    day = event["dividOperateDate"]
                    if not start <= day <= end:
                        continue
                    if day not in previous or (day, symbol) in rows:
                        raise ValueError(f"Unexpected or duplicate action on {day} for {symbol}")
                    rows[day, symbol] = action_row(event, symbol, ratio, previous[day])
        finally:
            if raw is None:
                baostock.logout()
        columns = ["date", "symbol", "net_per_share", "reference_price", "source", "gross",
                   "net_ratio", "announced", "bonus_per_share", "conversion_per_share", "listing_date", "unsupported"]
        with (stage / "dividends.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows[key] for key in sorted(rows))
        result = dict(start=start, end=end, symbols=len(symbols), events=len(rows), net_ratio=str(ratio),
                      unsupported=sum("unsupported" in r for r in rows.values()), output=str(out.resolve()),
                      raw=str(raw.resolve() if raw else (out / "raw").resolve()))
        (stage / "manifest.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
