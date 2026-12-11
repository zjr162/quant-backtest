import argparse
import csv
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

import duckdb

from .data import REQUIRED_FIELDS, create_snapshot, read_csv_rows
from .engine import Settings, backtest, cents, save_result


def decimal_argument(value: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("expected a decimal number") from error


def demo(destination: Path) -> dict:
    start = date(2024, 1, 2)
    sessions = [start + timedelta(days=offset) for offset in range(60)
                if (start + timedelta(days=offset)).weekday() < 5]
    previous = Decimal("10.00")
    bars = []
    for step, day in enumerate(sessions):
        close = previous + (Decimal("0.15") if step % 24 < 13 else Decimal("-0.22"))
        bars.append({
            "date": day, "symbol": "demo.stock", "open": previous,
            "high": max(previous, close), "low": min(previous, close), "close": close,
            "preclose": previous, "volume": 10000, "amount": 10000 * close,
            "is_trading": True, "is_st": False, "lower_limit": cents(previous * Decimal("0.9")),
            "upper_limit": cents(previous * Decimal("1.1")), "available_at": datetime.combine(day, time(18)),
        })
        previous = close
    return create_snapshot(destination, sessions, bars, {"name": "synthetic_demo"})


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Daily A-share backtesting with local Parquet snapshots")
    commands = root.add_subparsers(required=True, dest="command")
    sample = commands.add_parser("demo", help="create an offline synthetic dataset")
    sample.add_argument("--data", type=Path, required=True)

    ingest = commands.add_parser("ingest-csv", help="create a snapshot from daily data and a trading calendar")
    ingest.add_argument("--data", type=Path, required=True)
    ingest.add_argument("--bars", type=Path, required=True)
    ingest.add_argument("--calendar", type=Path, required=True)

    fetch = commands.add_parser("fetch-baostock", help="download a stock sample and store it locally")
    fetch.add_argument("--data", type=Path, required=True)
    fetch.add_argument("--start", type=date.fromisoformat, required=True)
    fetch.add_argument("--end", type=date.fromisoformat, required=True)
    fetch.add_argument("--symbol", action="append", required=True)
    fetch.add_argument("--index", action="append", default=[])
    fetch.add_argument("--approximate-main-board-limits", action="store_true")

    run = commands.add_parser("run", help="run the long/flat moving-average baseline")
    run.add_argument("--data", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--symbol", required=True)
    run.add_argument("--benchmark")
    run.add_argument("--start", type=date.fromisoformat, required=True)
    run.add_argument("--end", type=date.fromisoformat, required=True)
    run.add_argument("--fast", type=int, default=5)
    run.add_argument("--slow", type=int, default=20)
    run.add_argument("--cash", type=decimal_argument, default=Decimal("100000"))
    run.add_argument("--exposure", type=decimal_argument, default=Decimal("0.95"))
    run.add_argument("--commission-bps", type=decimal_argument, default=Decimal("3"))
    run.add_argument("--min-commission", type=decimal_argument, default=Decimal("5"))
    run.add_argument("--slippage-bps", type=decimal_argument, default=Decimal("5"))
    run.add_argument("--decision-time", type=time.fromisoformat, default=time(21))
    return root


def main():
    cli = parser()
    args = cli.parse_args()
    try:
        if args.command == "demo":
            result = demo(args.data)
        elif args.command == "ingest-csv":
            sessions = (row["date"] for row in read_csv_rows(args.calendar, {"date"}))
            result = create_snapshot(args.data, sessions, read_csv_rows(args.bars, REQUIRED_FIELDS), {
                "name": "csv", "bars": args.bars.name, "calendar": args.calendar.name,
            })
        elif args.command == "fetch-baostock":
            from .baostock_source import fetch_baostock

            result = fetch_baostock(args.data, args.start, args.end, args.symbol, args.index,
                                    args.approximate_main_board_limits)
        else:
            values = vars(args).copy()
            del values["command"], values["data"], values["out"]
            result, equity, orders = backtest(args.data, Settings(**values))
            save_result(args.out, result, equity, orders)
    except (ValueError, OSError, RuntimeError, duckdb.Error, csv.Error) as error:
        cli.exit(1, f"Error: {error}\n")
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
