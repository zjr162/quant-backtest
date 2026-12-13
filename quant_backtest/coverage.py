"""Preflight a V0 snapshot without reading reference accounts or submitting orders."""
import json
from pathlib import Path

import duckdb

from .universe import session_dates
from .v0_market import CANDIDATES_SQL, digest, open_snapshot, restrict_universe


def records(db, sql, params=()):
    cursor = db.execute(sql, params)
    fields = [column[0] for column in cursor.description]
    return [dict(zip(fields, row)) for row in cursor.fetchall()]


def potential_exit_gaps(db, days):
    """Follow each dropped candidate through blocked exits until re-entry or a tradable quote."""
    exits = db.execute("""
        WITH dates AS (
            SELECT day, lead(day) OVER (ORDER BY day) AS following
            FROM (SELECT unnest(?::DATE[]) AS day)
        )
        SELECT d.following, c.code
        FROM candidates c JOIN dates d ON c.day = d.day
        ANTI JOIN candidates n ON n.day = d.following AND n.code = c.code
        WHERE d.following IS NOT NULL ORDER BY d.following, c.code
    """, [days]).fetchall()
    if not exits:
        return []
    departures = {}
    for day, code in exits:
        departures.setdefault(str(day), set()).add(code)
    pending = {}
    gaps = []
    for offset in range(0, len(days), 22):
        block = days[offset:offset+22]
        codes = set(pending).union(*(departures.get(d, ()) for d in block))
        if not codes:
            continue
        state = db.execute("""
            WITH wanted AS (SELECT unnest(?::VARCHAR[]) AS code),
                 quotes AS (SELECT * FROM market WHERE day BETWEEN ? AND ? AND code IN (FROM wanted)),
                 ranks AS (SELECT * FROM candidates WHERE day BETWEEN ? AND ? AND code IN (FROM wanted))
            SELECT day, code, c.rank IS NOT NULL AS reentered,
                   m.paused OR m.last_price >= m.high_limit OR m.last_price <= m.low_limit AS blocked
            FROM quotes m FULL JOIN ranks c USING(day, code)
        """, [sorted(codes), block[0], block[-1], block[0], block[-1]]).fetchall()
        observed = {(str(d), code): (inside, blocked) for d, code, inside, blocked in state}
        for day in block:
            pending.update((code, day) for code in departures.get(day, ()))
            for code in sorted(pending):
                inside, blocked = observed.get((day, code), (False, None))
                if not inside and blocked is None:
                    gaps.append(dict(date=day, code=code, removed=pending[code]))
                if inside or not blocked:
                    del pending[code]
    return gaps


def inspect_market(data: Path, *, calendar=None, universe=None, start=None, end=None):
    path = data / "manifest.json"
    spec = json.loads(path.read_bytes())
    if spec.get("schema") != "v0-market-1" or spec.get("decision_time") != "09:35:00":
        raise ValueError("Expected V0 09:35 market snapshot")
    hashes = {"manifest": digest(path)}
    with duckdb.connect() as db:
        sessions = open_snapshot(db, data, spec)
        expected = [str(d) for d in session_dates(calendar)] if calendar else sessions
        if calendar:
            hashes["calendar"] = digest(calendar)
        quote_days = {str(d) for d, in db.execute("SELECT DISTINCT day FROM market").fetchall()}
        all_dates = sorted(set(sessions) | set(expected) | quote_days)
        start = start or all_dates[0]
        end = end or all_dates[-1]
        if start not in all_dates or end not in all_dates or start > end:
            raise ValueError("区间必须使用日历或快照中的交易日")
        days = [d for d in sessions if start <= d <= end]
        if not days:
            raise ValueError("该区间没有行情")
        if universe:
            pool = restrict_universe(db, universe, days, hashes)
        else:
            pool = None
            db.execute("CREATE VIEW selection AS SELECT * FROM valuations")
        db.execute(f"CREATE TEMP TABLE candidates AS {CANDIDATES_SQL}", [start, end])
        exit_gaps = potential_exit_gaps(db, days)
        db.execute("""
            CREATE TEMP TABLE checks AS
            SELECT c.day, c.code, c.rank, m.paused,
                CASE WHEN m.code IS NULL THEN 'missing_quote'
                     WHEN m.paused IS NULL THEN 'unknown_suspension'
                     WHEN NOT m.paused AND (m.last_price IS NULL OR m.last_price <= 0
                         OR m.low_limit IS NULL OR m.high_limit IS NULL
                         OR m.last_price NOT BETWEEN m.low_limit AND m.high_limit) THEN 'invalid_price'
                     WHEN m.close IS NULL OR m.close <= 0 THEN 'missing_close'
                     WHEN NOT m.paused AND m.opening_volume < 0 THEN 'invalid_volume'
                END AS issue,
                NOT m.paused AND m.opening_volume IS NULL AS volume_unknown
            FROM candidates c LEFT JOIN market m USING (day, code)
        """)
        missing = set(expected) - set(sessions)
        unexpected = set(sessions) - set(expected)
        no_market = set(sessions) - quote_days
        extra_market = quote_days - set(sessions)
        annual = {}
        session_set = set(sessions)
        for d in all_dates:
            if not start <= d <= end:
                continue
            year = int(d[:4])
            entry = annual.setdefault(year, dict(year=year, sessions=0, missing_days=[], unexpected_days=[],
                                                missing_market_days=[], extra_market_days=[], candidates=0,
                                                quote_issues=0, volume_unknown=0, active_symbols=0,
                                                paused=0, listed_symbols=0, valuation_rows=0, incomplete_valuations=0))
            entry["sessions"] += d in session_set
            for key, dates in (("missing_days", missing), ("unexpected_days", unexpected),
                               ("missing_market_days", no_market), ("extra_market_days", extra_market)):
                if d in dates:
                    entry[key].append(d)
        for row in records(db, """
            SELECT year(day) AS yr, count(DISTINCT code) AS listed_symbols, count(*) AS valuation_rows,
                   countif(market_cap IS NULL OR pb IS NULL) AS incomplete_valuations
            FROM valuations WHERE day BETWEEN ? AND ? GROUP BY yr
        """, [start, end]):
            annual[row.pop("yr")].update(row)
        for row in records(db, """
            SELECT year(day) AS yr, count(*) AS candidates, count(DISTINCT code) AS active_symbols,
                   countif(issue IS NOT NULL) AS quote_issues, countif(volume_unknown) AS volume_unknown,
                   countif(paused) AS paused
            FROM checks GROUP BY yr
        """):
            annual[row.pop("yr")].update(row)
        examples = records(db, """
            SELECT cast(day AS VARCHAR) AS date, code, rank, issue FROM checks
            WHERE issue IS NOT NULL ORDER BY day, rank LIMIT 20
        """)
        valuation_examples = records(db, """
            SELECT code, cast(min(day) AS VARCHAR) AS first_day, count(*) AS days,
                   countif(market_cap IS NULL) AS missing_cap, countif(pb IS NULL) AS missing_pb
            FROM valuations WHERE day BETWEEN ? AND ? AND (market_cap IS NULL OR pb IS NULL)
            GROUP BY code ORDER BY days DESC, code LIMIT 20
        """, [start, end])
        empty = [str(d) for d, in db.execute("""
            SELECT DISTINCT day FROM valuations WHERE day BETWEEN ? AND ?
            EXCEPT SELECT day FROM candidates ORDER BY day
        """, [start, end]).fetchall()]
    gaps = any(y["missing_days"] or y["unexpected_days"] or y["missing_market_days"]
               or y["extra_market_days"] or y["quote_issues"] for y in annual.values())
    warnings = []
    if calendar is None:
        warnings.append("未核验外部交易日历")
    if empty:
        warnings.append("存在无候选的交易日")
    if exit_gaps:
        first = exit_gaps[0]
        warnings.append(f"调出后可能缺少卖出报价，共 {len(exit_gaps)} 处，首处 {first['date']} {first['code']}。仅在仍有持仓时影响运行")
    if any(y["volume_unknown"] for y in annual.values()):
        warnings.append("非停牌候选缺少开盘五分钟成交量")
    if any(y["incomplete_valuations"] for y in annual.values()):
        warnings.append("部分上市证券缺少市值或 PB，需核查原因")
    return dict(start=start, end=end, source_format=spec.get("source_format", "observer"),
                calendar_checked=calendar is not None, coverage=spec.get("coverage", "observer_subset"),
                universe=pool, annual=list(annual.values()), empty_candidate_days=empty,
                quote_examples=examples, valuation_examples=valuation_examples,
                potential_exit_gaps=exit_gaps, has_gaps=gaps, warnings=warnings, sha256=hashes)
