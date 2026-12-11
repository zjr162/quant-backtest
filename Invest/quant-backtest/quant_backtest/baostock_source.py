import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import baostock

from .data import create_snapshot
from .engine import cents


FIELDS = "date,code,open,high,low,close,preclose,volume,amount"
MAIN_BOARD = re.compile(r"(?:sh\.(?:600|601|603|605)|sz\.(?:000|001|002|003))\d{3}")


def check_response(result, operation: str):
    if result.error_code != "0":
        raise RuntimeError(f"BaoStock {operation} failed ({result.error_code}): {result.error_msg}")


def records(result, operation: str):
    check_response(result, operation)
    while result.next():
        yield dict(zip(result.fields, result.get_row_data(), strict=True))
    check_response(result, operation)


def main_board_limits(symbol: str, day: date, ipo: date | None, preclose: Decimal, is_st: bool):
    if not MAIN_BOARD.fullmatch(symbol) or ipo is None or day < ipo + timedelta(days=60) or is_st or not preclose:
        return None, None
    return cents(preclose * Decimal("0.90")), cents(preclose * Decimal("1.10"))


def bars_for(symbol: str, start: date, end: date, *, index: bool, approximate_limits: bool):
    ipo = None
    if approximate_limits and not index and MAIN_BOARD.fullmatch(symbol):
        basic = baostock.query_stock_basic(code=symbol)
        listing = list(records(basic, f"stock basic {symbol}"))
        if listing and listing[0].get("ipoDate"):
            ipo = date.fromisoformat(listing[0]["ipoDate"])

    result = baostock.query_history_k_data_plus(
        symbol, FIELDS if index else f"{FIELDS},tradestatus,isST",
        start_date=start.isoformat(), end_date=end.isoformat(), frequency="d", adjustflag="3",
    )
    found = False
    for row in records(result, f"daily bars {symbol}"):
        found = True
        day = date.fromisoformat(row["date"])
        reference = Decimal(row["preclose"] or "0")
        tradable = index or row["tradestatus"] == "1"
        is_st = not index and row["isST"] == "1"
        lower, upper = main_board_limits(symbol, day, ipo, reference, is_st)
        yield {
            "date": day, "symbol": row["code"], "open": row["open"], "high": row["high"],
            "low": row["low"], "close": row["close"], "preclose": reference or None,
            "volume": row["volume"] or 0, "amount": row["amount"] or 0,
            "is_trading": tradable, "is_st": is_st, "lower_limit": lower, "upper_limit": upper,
            "available_at": datetime.combine(day, time(21)),
        }
    if not found:
        raise ValueError(f"BaoStock returned no daily bars for {symbol} in the requested range")


def fetch_baostock(
    destination: Path, start: date, end: date, symbols: list[str], indexes: list[str], approximate_limits: bool,
) -> dict:
    symbols = list(dict.fromkeys(symbols))
    indexes = list(dict.fromkeys(indexes))
    if set(symbols) & set(indexes):
        raise ValueError("A code cannot be submitted as both stock and index")
    if any(not re.fullmatch(r"(?:sh|sz)\.\d{6}", code) for code in symbols + indexes):
        raise ValueError("Use BaoStock codes such as sh.600000 or sz.000001")
    if destination.exists():
        raise FileExistsError(f"Output already exists: {destination}")
    if start < date(2010, 1, 1) or end < start:
        raise ValueError("Use an ordered date range starting in 2010 or later")

    def daily_bars():
        for code in symbols:
            yield from bars_for(code, start, end, index=False, approximate_limits=approximate_limits)
        for code in indexes:
            yield from bars_for(code, start, end, index=True, approximate_limits=False)

    check_response(baostock.login(), "login")
    try:
        response = baostock.query_trade_dates(start_date=start.isoformat(), end_date=end.isoformat())
        sessions = [row["calendar_date"] for row in records(response, "trade calendar")
                    if row["is_trading_day"] == "1"]
        return create_snapshot(destination, sessions, daily_bars(), {
            "name": "BaoStock",
            "symbols": symbols,
            "indexes": indexes,
            "available_at_assumption": "21:00 Asia/Shanghai trading date",
            "price_limits": "estimated_regular_main_board" if approximate_limits else "unknown",
        })
    finally:
        baostock.logout()
