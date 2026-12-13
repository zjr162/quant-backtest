import argparse
import csv
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

import duckdb

from .data import REQUIRED_FIELDS, create_snapshot, read_csv_rows
from .engine import Settings, backtest, cents, save_result
from .dividends import prepare_dividends
from .reference import inspect_reference
from .universe import build_universe
from .v0_replay import replay_reference
from .v0_market import extract_market, run_market
from .audit import audit
from .market_import import import_market
from .coverage import inspect_market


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

    universe = commands.add_parser("build-universe", help="reconstruct daily membership and annual turnover")
    universe.add_argument("--calendar", required=True, type=Path)
    universe.add_argument("--records", required=True, type=Path)
    universe.add_argument("--mode", required=True, choices=["snapshots", "events"])
    universe.add_argument("--source", required=True)
    universe.add_argument("--decision", required=True, type=time.fromisoformat)
    universe.add_argument("--out", required=True, type=Path)

    reference = commands.add_parser("inspect-reference", help="check a JoinQuant V0 JSONL export")
    reference.add_argument("path", type=Path)
    reference.add_argument("--strategy", type=Path, help="original V0 source for the SHA-256 check")

    actions = commands.add_parser("prepare-dividends", help="prepare BaoStock cash actions for a V0 trace")
    actions.add_argument("path", type=Path)
    actions.add_argument("--net-ratio", required=True, type=decimal_argument, help="assumed net / gross dividend")
    actions.add_argument("--raw", type=Path, help="reuse a complete raw cache for the same window offline")
    actions.add_argument("--out", required=True, type=Path)

    replay = commands.add_parser("replay-v0", help="independently replay a daily small-cap V0 reference")
    replay.add_argument("path", type=Path, help="JoinQuant observer JSONL")
    replay.add_argument("--strategy", type=Path, help="original V0 source for the SHA-256 check")
    replay.add_argument("--minute-bars", type=Path, help="JoinQuant unadjusted 1m CSV with time,code,close")
    replay.add_argument("--rank-locally", action="store_true", help="rank by previous market cap, then code")
    replay.add_argument("--dividends", type=Path, help="pre-open net dividends and ex-dividend reference prices")
    replay.add_argument("--factors", type=Path, help="JoinQuant post-adjustment time,code,factor for dividend dates")
    replay.add_argument("--audit-all", action="store_true", help="continue on differences and trace their impact")
    replay.add_argument("--out", type=Path, help="new directory for the local order, position and equity ledger")

    extract = commands.add_parser("extract-v0-market", help="build a market-only V0 Parquet snapshot")
    extract.add_argument("path", type=Path)
    extract.add_argument("--minute-bars", type=Path, required=True)
    extract.add_argument("--out", type=Path, required=True)

    local = commands.add_parser("run-v0", help="run small-cap V0 from market data without a reference account")
    local.add_argument("--data", type=Path, required=True)
    local.add_argument("--initial", type=decimal_argument, default=Decimal("100000"))
    local.add_argument("--start", help="first trading day of the complete run, YYYY-MM-DD")
    local.add_argument("--end", help="last trading day, YYYY-MM-DD")
    local.add_argument("--resume", type=Path, help="extend a completed prefix on the same snapshot")
    local.add_argument("--dividends", type=Path)
    local.add_argument("--factors", type=Path)
    local.add_argument("--universe", type=Path, help="optional dated build-universe directory, cutoff <= 09:00")
    local.add_argument("--out", type=Path, required=True)

    ingest = commands.add_parser("ingest-csv", help="create a snapshot from daily data and a trading calendar")
    ingest.add_argument("--data", type=Path, required=True)
    ingest.add_argument("--bars", type=Path, required=True)
    ingest.add_argument("--calendar", type=Path, required=True)

    coverage = commands.add_parser("inspect-v0-market", help="check candidate and calendar coverage by year")
    coverage.add_argument("--data", type=Path, required=True)
    coverage.add_argument("--calendar", type=Path)
    coverage.add_argument("--universe", type=Path)
    coverage.add_argument("--start")
    coverage.add_argument("--end")
    market = commands.add_parser("import-v0-market", help="import an independent JoinQuant Research stream")
    market.add_argument("source", type=Path)
    market.add_argument("--part", action="append", type=Path, default=[], help="subsequent export in trading order")
    market.add_argument("--calendar", type=Path, help="independent date CSV covering exactly the imported sessions")
    market.add_argument("--out", type=Path, required=True)
    check = commands.add_parser("audit-v0", help="compare a saved V0 run to a JoinQuant export")
    for name in ("trace", "strategy", "market", "result"):
        check.add_argument("--" + name, type=Path, required=True)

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
        elif args.command == "build-universe":
            result = build_universe(args.calendar, args.records, args.out, args.source, args.mode, args.decision)
        elif args.command == "inspect-reference":
            result = inspect_reference(args.path, args.strategy)
        elif args.command == "prepare-dividends":
            result = prepare_dividends(args.path, args.out, args.net_ratio, args.raw)
        elif args.command == "extract-v0-market":
            result = extract_market(args.path, args.minute_bars, args.out)
        elif args.command == "inspect-v0-market":
            result = inspect_market(args.data, calendar=args.calendar, universe=args.universe,
                                    start=args.start, end=args.end)
        elif args.command == "import-v0-market":
            result = import_market(args.source, args.out, parts=args.part, calendar=args.calendar)
        elif args.command == "audit-v0":
            result = audit(args.trace, args.strategy, args.market, args.result)
        elif args.command == "run-v0":
            result = run_market(args.data, args.out, args.initial, args.dividends, args.factors,
                                start=args.start, end=args.end, universe=args.universe, resume=args.resume)
        elif args.command == "replay-v0":
            result = replay_reference(args.path, args.strategy, args.out, args.minute_bars,
                                      args.rank_locally, args.dividends, audit_all=args.audit_all, factors=args.factors)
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
    if args.command == "inspect-v0-market" and result["has_gaps"]:
        cli.exit(2)
    if args.command in ("replay-v0", "audit-v0") and not result["matched"]:
        cli.exit(2)


if __name__ == "__main__":
    main()
