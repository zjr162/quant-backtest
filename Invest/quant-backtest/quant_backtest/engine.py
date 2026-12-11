import csv
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import duckdb

from .data import History, publish_directory


CENT = Decimal("0.01")
LOT = 100
STAMP_CHANGE = date(2023, 8, 28)


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Settings:
    symbol: str
    start: date
    end: date
    benchmark: str | None = None
    fast: int = 5
    slow: int = 20
    cash: Decimal = Decimal("100000")
    exposure: Decimal = Decimal("0.95")
    commission_bps: Decimal = Decimal("3")
    min_commission: Decimal = Decimal("5")
    slippage_bps: Decimal = Decimal("5")
    decision_time: time = time(21)

    def validate(self):
        amounts = (self.cash, self.exposure, self.commission_bps, self.min_commission, self.slippage_bps)
        if not all(value.is_finite() for value in amounts):
            raise ValueError("Cash, exposure and costs must be finite")
        if self.start < date(2010, 1, 1) or self.end < self.start or not 1 <= self.fast < self.slow:
            raise ValueError("Use dates from 2010 onward and 1 <= fast < slow")
        if cents(self.cash) <= 0 or not 0 < self.exposure <= 1:
            raise ValueError("Use positive cash and exposure in (0, 1]")
        if not 0 <= self.slippage_bps < 10000 or self.commission_bps < 0 or self.min_commission < 0:
            raise ValueError("Use non-negative costs and slippage below 10000 bps")
        if self.decision_time.tzinfo is not None or self.decision_time < time(15):
            raise ValueError("decision_time must be local Asia/Shanghai time at or after 15:00")


def moving_average(history: History, settings: Settings) -> bool | None:
    closes = history.closes(settings.symbol, settings.slow)
    if len(closes) < settings.slow or closes[-1][0] != history.decision_at.date():
        return None
    prices = [price for _, price in closes]
    return sum(prices[-settings.fast:]) * settings.slow > sum(prices) * settings.fast


def fees(notional: Decimal, buying: bool, day: date, settings: Settings) -> Decimal:
    commission = cents(max(settings.min_commission, notional * settings.commission_bps / 10000))
    stamp_rates = Decimal("0.001") if day < STAMP_CHANGE else Decimal("0.0005")
    return commission if buying else commission + cents(notional * stamp_rates)


def match(requested: int, quote, cash: Decimal, day: date, settings: Settings):
    if quote is None or not quote[2]:
        return 0, None, Decimal(0), "no_open" if quote is None else "suspended"
    opening, _, _, lower, upper = quote
    if lower is None or upper is None:
        return 0, None, Decimal(0), "missing_price_limits"
    if not lower <= opening <= upper:
        return 0, None, Decimal(0), "open_outside_price_limits"

    buying = requested > 0
    if (buying and opening == upper) or (not buying and opening == lower):
        return 0, None, Decimal(0), "buy_at_upper_limit" if buying else "sell_at_lower_limit"

    slip = settings.slippage_bps / 10000
    price = min(upper, max(lower, cents(opening * (1 + slip if buying else 1 - slip))))
    quantity = abs(requested)
    if buying:
        # Binary search the affordable lot count using only cash and opening information.
        left, right = 0, quantity // LOT
        while left < right:
            middle = (left + right + 1) // 2
            notional = middle * LOT * price
            if notional + fees(notional, True, day, settings) <= cash:
                left = middle
            else:
                right = middle - 1
        quantity = left * LOT
        if quantity == 0:
            return 0, None, Decimal(0), "insufficient_cash"

    fee = fees(quantity * price, buying, day, settings)
    if not buying and fee > cash + quantity * price:
        return 0, None, Decimal(0), "insufficient_cash_for_fees"
    filled = quantity if buying else -quantity
    return filled, price, fee, "filled" if filled == requested else "partial_cash"


def backtest(snapshot: Path, settings: Settings, signal=moving_average):
    settings.validate()
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1:
        raise ValueError("Unsupported snapshot schema version")
    first_date = date.fromisoformat(manifest["calendar_start"])
    last_date = date.fromisoformat(manifest["calendar_end"])
    if settings.start < first_date or settings.end > last_date:
        raise ValueError("Requested dates fall outside the snapshot trading calendar")

    cash = cents(settings.cash)
    shares = 0
    last_mark = None
    pending = None
    equity = []
    orders = []
    benchmark_base = None
    seen_symbol = False

    with duckdb.connect() as db:
        db.read_parquet(str(snapshot / "bars.parquet")).create_view("bars")
        db.read_parquet(str(snapshot / "calendar.parquet")).create_view("calendar")
        sessions = db.execute("""
            SELECT date FROM calendar WHERE date BETWEEN ? AND ? ORDER BY date
        """, [settings.start, settings.end]).fetchall()
        if not sessions:
            raise ValueError("No trading sessions in the requested range")
        for (day,) in sessions:
            opening_rows = db.execute("""
                SELECT open, preclose, is_trading, lower_limit, upper_limit
                FROM bars WHERE date = ? AND symbol = ?
            """, [day, settings.symbol]).fetchall()
            quote = opening_rows[0] if opening_rows else None
            seen_symbol = seen_symbol or quote is not None
            if shares and (quote is None or quote[1] != last_mark):
                raise ValueError(f"Missing held bar or changed previous-close reference: {settings.symbol} {day}. "
                                 "Check corporate actions or provider history before continuing.")

            if pending is not None:
                signal_date, requested = pending
                filled, price, fee, status = match(requested, quote, cash, day, settings)
                if filled:
                    cash = cents(cash - filled * price - fee)
                    shares += filled
                orders.append({"signal_date": signal_date, "date": day, "requested": requested,
                               "filled": filled, "price": price, "fees": fee, "status": status})
                pending = None

            history = History(db, datetime.combine(day, settings.decision_time))
            mark = history.closes(settings.symbol, 1, traded_only=False)
            close = mark[-1][1] if mark and mark[-1][0] == day else None
            if shares and close is None:
                raise ValueError(f"Held stock has no close available at the decision time: {settings.symbol} {day}")
            last_mark = close
            value = cents(cash + shares * (close or 0))

            benchmark_level = None
            if settings.benchmark:
                observed = history.closes(settings.benchmark, 1, traded_only=False)
                if observed and observed[0][0] == day:
                    benchmark_price = observed[0][1]
                    benchmark_base = benchmark_base or benchmark_price
                    benchmark_level = benchmark_price / benchmark_base
            equity.append({"date": day, "cash": cash, "shares": shares, "close": close,
                           "equity": value, "benchmark_level": benchmark_level})

            target_long = signal(history, settings)
            if target_long is True and shares == 0 and close is not None:
                lots = int(value * settings.exposure / (close * LOT))
                if lots:
                    pending = day, lots * LOT
            elif target_long is False and shares:
                pending = day, -shares

    if not seen_symbol:
        raise ValueError(f"No bars for {settings.symbol} in the requested range")
    if settings.benchmark and benchmark_base is None:
        raise ValueError(f"No visible benchmark bars for {settings.benchmark} in the requested range")

    initial = cents(settings.cash)
    peak = initial
    drawdown = Decimal(0)
    for row in equity:
        peak = max(peak, row["equity"])
        drawdown = max(drawdown, 1 - row["equity"] / peak)
    average_equity = sum(row["equity"] for row in equity) / len(equity)
    requested_total = sum(abs(order["requested"]) for order in orders)
    filled_total = sum(abs(order["filled"]) for order in orders)
    turnover = sum(abs(order["filled"]) * order["price"] for order in orders if order["filled"])
    benchmark_end = equity[-1]["benchmark_level"]
    summary = {
        "engine_version": "0.1.0",
        "settings": asdict(settings),
        "snapshot": manifest,
        "first_session": equity[0]["date"],
        "last_session": equity[-1]["date"],
        "final_equity": equity[-1]["equity"],
        "net_return": float(equity[-1]["equity"] / initial - 1),
        "benchmark_return": float(benchmark_end - 1) if benchmark_end is not None else None,
        "max_drawdown": float(drawdown),
        "total_fees": sum(order["fees"] for order in orders),
        "turnover_over_average_equity": float(turnover / average_equity),
        "orders": len(orders),
        "unfilled_share_ratio": 1 - filled_total / requested_total if requested_total else 0.0,
        "pending_after_last_close": pending,
    }
    return summary, equity, orders


def save_result(destination: Path, summary: dict, equity: list[dict], orders: list[dict]):
    with publish_directory(destination) as stage:
        for filename, rows, fields in (
            ("equity.csv", equity, ["date", "cash", "shares", "close", "equity", "benchmark_level"]),
            ("orders.csv", orders, ["signal_date", "date", "requested", "filled", "price", "fees", "status"]),
        ):
            with (stage / filename).open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
        (stage / "summary.json").write_text(
            json.dumps(summary, indent=2, default=str) + "\n", encoding="utf-8"
        )
