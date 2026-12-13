"""Extract market-only V0 snapshots and run the local strategy from Parquet."""
import csv
from datetime import date, time
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import duckdb

from .data import publish_directory
from .reference import reference_records
from .v0_replay import Account, decision_inputs, load_dividends, load_factors, minute_closes


TABLES = {
    "valuations": dict(day="DATE", previous_day="DATE", code="VARCHAR", is_st="BOOLEAN",
                       market_cap="DOUBLE", pb="DOUBLE"),
    "market": dict(day="DATE", code="VARCHAR", paused="BOOLEAN", low_limit="DECIMAL(18,6)",
                   high_limit="DECIMAL(18,6)", last_price="DECIMAL(18,6)", opening_volume="BIGINT",
                   close="DECIMAL(18,6)"),
}


CANDIDATES_SQL = """
    SELECT day, code, row_number() OVER (PARTITION BY day ORDER BY market_cap, code) AS rank
    FROM selection WHERE day BETWEEN ? AND ? AND NOT is_st AND pb > 0 AND market_cap IS NOT NULL
    QUALIFY rank <= 120
"""


def open_snapshot(db, data, manifest):
    for name in TABLES:
        path = data / f"{name}.parquet"
        if digest(path) != manifest["sha256"].get(path.name):
            raise ValueError(f"Market snapshot checksum mismatch: {path.name}")
        db.read_parquet(str(path)).create_view(name)
    calendar = [str(r[0]) for r in db.execute("SELECT DISTINCT day FROM valuations ORDER BY day").fetchall()]
    if not calendar or calendar != manifest["sessions"]:
        raise ValueError("Market calendar mismatch")
    return calendar


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def extract_market(trace: Path, minutes: Path, out: Path):
    with publish_directory(out) as stage, duckdb.connect() as db:
        valuations = stage.parent / "valuations.csv"
        market = stage.parent / "market.csv"
        previous = None
        volume_count = 0
        with valuations.open("w", newline="", encoding="utf-8") as vf, market.open(
                "w", newline="", encoding="utf-8") as mf:
            vw, mw = csv.writer(vf), csv.writer(mf)
            vw.writerow(TABLES["valuations"])
            mw.writerow(TABLES["market"])
            for row in reference_records(trace):
                if row["type"] == "run":
                    days = row["expected_days"]
                    prices = minute_closes(minutes, days)
                    continue
                if row["type"] != "day":
                    continue
                day = row["date"]
                prior = row.get("previous_trade_date")
                if not prior or date.fromisoformat(prior) >= date.fromisoformat(day) or (previous and prior != previous):
                    raise ValueError(f"Invalid previous trading date on {day}")
                if (row.get("selection_at") != day + " 09:00:00" or row.get("trade_at") != day + " 09:35:00"
                        or row.get("close_at") != day + " 15:30:00" or row["input_errors"]):
                    raise ValueError(f"Incomplete or unexpected V0 callbacks on {day}")
                if not row.get("universe") or not row.get("decision_quotes"):
                    raise ValueError(f"Missing V0 market data on {day}")
                for code, st, cap, pb in row["universe"]:
                    if type(st) is not bool or not code:
                        raise ValueError(f"Invalid universe row on {day}: {code}")
                    vw.writerow([day, prior, code, st, cap, pb])
                quotes, _, _ = decision_inputs(row, prices)
                closes = {}
                for bar in row["daily_bars"]:
                    if bar["code"] in closes or bar["time"][:10] != day:
                        raise ValueError(f"Invalid daily bar on {day}: {bar['code']}")
                    closes[bar["code"]] = bar["close"]
                for code, q in quotes.items():
                    volume = q.get("opening_volume")
                    volume_count += volume is not None
                    mw.writerow([day, code, q["paused"], q.get("low_limit"), q.get("high_limit"),
                                 None if q["paused"] else q["last_price"], volume, closes.get(code)])
                previous = day
        hashes = write_snapshot(stage, db, days, volume_count)
    return dict(output=str(out.resolve()), days=len(days), sha256=hashes, volume_observations=volume_count)


def write_snapshot(stage, db, days, volume_count, **metadata):
    hashes = {}
    for name, schema in TABLES.items():
        db.read_csv(str(stage.parent / f"{name}.csv"), columns=schema, header=True).create_view(name)
        duplicate = db.execute(f"SELECT day, code FROM {name} GROUP BY day, code HAVING count(*)>1 LIMIT 1").fetchone()
        if duplicate:
            raise ValueError(f"Duplicate {name} key: {duplicate}")
        path = stage / f"{name}.parquet"
        db.sql(f"SELECT * FROM {name} ORDER BY day, code").write_parquet(str(path), compression="zstd")
        hashes[path.name] = digest(path)
    manifest = dict(schema="v0-market-1", sessions=days, sha256=hashes,
                    market_source="JoinQuant", decision_time="09:35:00", timezone="Asia/Shanghai",
                    volume_observations=volume_count, **metadata)
    (stage / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return hashes


def restrict_universe(db, universe, days, hashes):
    """Validate the dated input before ranking, leaving held-stock quotes intact."""
    manifest = universe / "manifest.json"
    members = universe / "members.parquet"
    info = json.loads(manifest.read_bytes())
    cutoff = time.fromisoformat(info["decision_time"])
    if info["timezone"] != "Asia/Shanghai" or cutoff.tzinfo or cutoff > time(9):
        raise ValueError("V0 要求股票池在上海时间 09:00 选股前已知（含 09:00）")
    hashes["universe"] = digest(manifest)
    hashes["members"] = digest(members)
    if hashes["members"] != info["sha256"]["members"]:
        raise ValueError("股票池成分哈希不匹配")
    db.read_parquet(str(members)).create_view("members")
    counts = db.execute("""
        SELECT date, count(*), count(DISTINCT symbol) FROM members
        WHERE date BETWEEN ? AND ? GROUP BY date ORDER BY date
    """, [days[0], days[-1]]).fetchall()
    covered = [str(d) for d, n, unique in counts if n == unique]
    if covered != days:
        raise ValueError(f"股票池交易日缺失、多余或成分重复 {sorted(set(days) ^ set(covered))[:5]}")
    missing = db.execute("""
        SELECT m.date, m.symbol FROM members m ANTI JOIN valuations v
        ON m.date = v.day AND m.symbol = v.code
        WHERE m.date BETWEEN ? AND ? ORDER BY m.date, m.symbol LIMIT 1
    """, [days[0], days[-1]]).fetchone()
    if missing:
        raise ValueError(f"成分缺少证券记录 {missing[0]} {missing[1]}")
    db.execute("""
        CREATE VIEW selection AS SELECT v.* FROM valuations v
        SEMI JOIN members m ON m.date = v.day AND m.symbol = v.code
    """)
    return dict(source=info["source"], decision_time=info["decision_time"],
                mode=info["mode"], member_days=sum(n for _, n, _ in counts))


def quote_batches(db, calendar, days, ranked, account):
    """Bound conversion to Python to possible orders and positions in each block."""
    actual = [str(r[0]) for r in db.execute("SELECT DISTINCT day FROM market ORDER BY day").fetchall()]
    if actual != calendar:
        raise ValueError(f"Market session mismatch: {sorted(set(actual) ^ set(calendar))[:5]}")
    for offset in range(0, len(days), 22):
        block = [date.fromisoformat(s) for s in days[offset:offset + 22]]
        # This union controls I/O only. Strategy decisions receive today's list alone.
        symbols = set(account.shares)
        for day in block:
            symbols.update(ranked.get(day, ()))
        batches = dict(db.execute("""
            SELECT day, list(struct_pack(code := code, paused := paused, low_limit := low_limit,
                   high_limit := high_limit, last_price := last_price, opening_volume := opening_volume,
                   close := close) ORDER BY code)
            FROM market WHERE day BETWEEN ? AND ? AND code IN (SELECT unnest(?::VARCHAR[]))
            GROUP BY day
        """, [block[0], block[-1], sorted(symbols)]).fetchall())
        for day in block:
            yield day, batches.get(day, [])


def restore_prefix(folder, ledger, days, initial, hashes, account):
    """Copy a verified prefix and restore the previous close in original position order."""
    summary = json.loads((folder / "summary.json").read_bytes())
    path = folder / "ledger.jsonl"
    n = summary["days"]
    if (not 0 < n < len(days) or summary["start"] != days[0] or summary["end"] != days[n-1]
            or Decimal(summary["initial_cash"]) != initial or summary["sha256"] != hashes):
        raise ValueError("续跑要求相同输入、引擎、起点和本金，且原区间为严格前缀")
    if digest(path) != summary.get("ledger_sha256"):
        raise ValueError("续跑账本哈希不匹配")
    peak, drawdown, fees = initial, Decimal(0), Decimal(0)
    requests = fills = 0
    with path.open(encoding="utf8") as stream:
        for day, line in zip(days[:n], stream, strict=True):
            row = json.loads(line)
            if row["date"] != day:
                raise ValueError(f"续跑账本日期不符 {day}")
            equity = Decimal(row["total_value"])
            peak = max(peak, equity)
            drawdown = max(drawdown, 1 - equity / peak)
            requests += len(row["requests"])
            fills += sum(bool(r["filled"]) for r in row["requests"])
            fees += sum(Decimal(r["fee"]) for r in row["requests"])
            ledger.write(line)
    positions = row["positions"]
    account.cash = Decimal(row["available_cash"])
    account.equity = equity
    account.shares = {code: p["total_amount"] for code, p in positions.items()}
    account.closing_prices = {code: Decimal(p["price"]) for code, p in positions.items()}
    account.avg_cost = {code: Decimal(p["avg_cost"]) for code, p in positions.items() if p["avg_cost"] is not None}
    marked = sum(amount * account.closing_prices[code] for code, amount in account.shares.items())
    if account.cash + marked != equity or equity != Decimal(summary["closing_equity"]):
        raise ValueError("续跑期初资产核对失败")
    return n, peak, drawdown, requests, fills, fees


def run_market(data: Path, out: Path, initial: Decimal, dividends=None, factors=None, *,
               start=None, end=None, universe: Path | None = None, resume: Path | None = None):
    manifest = json.loads((data / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema") != "v0-market-1":
        raise ValueError("Expected a V0 market snapshot")
    days = manifest["sessions"]
    account = Account(dict(available_cash=initial, total_value=initial, positions={}))
    if factors and not dividends:
        raise ValueError("--factors requires --dividends")
    events = load_dividends(dividends, days) if dividends else {}
    factor_data = load_factors(factors) if factors else None
    hashes = {"manifest": digest(data / "manifest.json"), "engine": digest(Path(__file__)),
              "account": digest(Path(__file__).with_name("v0_replay.py"))}
    for label, path in (("dividends", dividends), ("factors", factors)):
        if path:
            hashes[label] = digest(path)
    peak, drawdown = initial, Decimal(0)
    requests = fills = 0
    fees = Decimal(0)
    previous = None
    with publish_directory(out) as stage, duckdb.connect() as db:
        calendar = open_snapshot(db, data, manifest)
        start = days[0] if start is None else start
        end = days[-1] if end is None else end
        if start not in days or end not in days or start > end:
            raise ValueError("请选择快照内的交易日，结束日期不能早于开始日期")
        days = days[days.index(start):days.index(end) + 1]
        if universe is not None:
            pool = restrict_universe(db, universe, days, hashes)
        else:
            db.execute("CREATE VIEW selection AS SELECT * FROM valuations")
            pool = None
        with (stage / "ledger.jsonl").open("w", encoding="utf-8") as ledger:
            offset = 0
            if resume is not None:
                offset, peak, drawdown, requests, fills, fees = restore_prefix(
                    resume, ledger, days, initial, hashes, account)
                previous = days[offset-1]
            ranked = dict(db.execute(f"""
                SELECT day, list(code ORDER BY rank) FROM ({CANDIDATES_SQL}) GROUP BY day
            """, [days[offset], end]).fetchall())
            for session, rows in quote_batches(db, calendar, days[offset:], ranked, account):
                day = session.isoformat()
                candidates = ranked.get(session, [])
                quotes = {r["code"]: r for r in rows}
                required = set(candidates).union(account.shares)
                missing = required - quotes.keys()
                if missing:
                    raise ValueError(f"Missing decision data on {day}: {sorted(missing)}")
                closes = {code: row.pop("close") for code, row in quotes.items()}
                local = account.session(session, candidates, quotes, closes, events.get(day),
                                        factors=factor_data, previous=previous)
                previous = day
                peak = max(peak, account.equity)
                drawdown = max(drawdown, 1 - account.equity / peak)
                requests += len(local["requests"])
                fills += sum(r["filled"] != 0 for r in local["requests"])
                fees += sum(r["fee"] for r in local["requests"])
                local["candidates"] = candidates
                ledger.write(json.dumps(local, default=str) + "\n")
        summary = dict(start=days[0], end=days[-1], days=len(days), initial_cash=initial,
                       closing_equity=account.equity, closing_cash=account.cash, requests=requests,
                       fills=fills, fees=fees, net_return=float(account.equity / initial - 1),
                       max_drawdown=float(drawdown), sha256=hashes, output=str(out.resolve()))
        if pool is not None:
            summary["universe"] = pool
        summary["ledger_sha256"] = digest(stage / "ledger.jsonl")
        if resume is not None:
            summary["resumed_through"] = days[offset-1]
        (stage / "summary.json").write_text(json.dumps(summary, default=str, indent=2), encoding="utf-8")
    return summary
