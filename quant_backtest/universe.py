"""Build an as-of universe for one decision time from dated snapshots or events."""
import csv
from datetime import date, datetime, time
import hashlib
import json
from pathlib import Path

import duckdb

from .data import publish_directory, read_csv_rows


def session_dates(calendar):
    sessions = {}
    previous = None
    for row in read_csv_rows(calendar, {"date"}):
        day = date.fromisoformat(row["date"] or "")
        if previous and day <= previous:
            raise ValueError(f"Calendar must be strictly increasing at {day}")
        count = row.get("expected_count")
        sessions[day] = int(count) if count else None
        previous = day
    if not sessions:
        raise ValueError("Empty calendar")
    return sessions


def dated_changes(path, sessions, decision, mode):
    fields = {"date", "symbol", "available_at"}
    if mode == "events":
        fields.add("action")
    first = next(iter(sessions))
    current = None
    batch = {}
    for row in read_csv_rows(path, fields):
        day = date.fromisoformat(row["date"] or "")
        symbol = (row["symbol"] or "").strip()
        if day not in sessions or (current and day < current):
            raise ValueError(f"Unexpected or unsorted effective date {day}")
        if day != current:
            if current:
                yield current, batch
            current, batch = day, {}
        if not symbol or symbol in batch:
            raise ValueError(f"Empty or duplicate symbol on {day}: {symbol}")
        stamp = row["available_at"] or ""
        if len(stamp) < 16 or stamp[10] not in ("T", " "):
            raise ValueError(f"Missing availability time on {day} for {symbol}")
        known = datetime.fromisoformat(stamp)
        if known.tzinfo is not None or known > datetime.combine(day, decision):
            raise ValueError(f"Unavailable at decision on {day} for {symbol}: {known}")
        action = "member" if mode == "snapshots" else row["action"]
        if mode == "events" and action not in ({"initial"} if day == first else {"add", "remove"}):
            raise ValueError(f"Invalid action {action} on {day} for {symbol}")
        batch[symbol] = (action, known)
    if current:
        yield current, batch


def rebuild(sessions, batches, mode, daily, changes):
    members = set()
    next_day, batch = next(batches, (None, {}))
    for index, (day, expected) in enumerate(sessions.items()):
        if next_day != day and (mode == "snapshots" or index == 0):
            raise ValueError(f"Missing membership list on {day}")
        if next_day == day:
            if mode == "snapshots":
                incoming = batch.keys() - members
                outgoing = members - batch.keys()
            else:
                outgoing = {s for s, (action, _) in batch.items() if action == "remove"}
                incoming = batch.keys() - outgoing
                invalid = (outgoing - members) | (incoming & members)
                if invalid:
                    raise ValueError(f"Invalid membership transition on {day}: {sorted(invalid)}")
            members.difference_update(outgoing)
            members.update(incoming)
            # An absence is observable only once the complete snapshot is available.
            complete_at = max(stamp for _, stamp in batch.values())
            for action, symbols in (("remove", outgoing), ("add" if index else "initial", incoming)):
                for symbol in sorted(symbols):
                    known = complete_at if mode == "snapshots" else batch[symbol][1]
                    changes.writerow([day, symbol, action, known])
            next_day, batch = next(batches, (None, {}))
        if not members or (expected is not None and len(members) != expected):
            raise ValueError(f"Membership count on {day}: {len(members)}, expected {expected or 'positive'}")
        daily.writerows((day, symbol) for symbol in sorted(members))


def build_universe(calendar: Path, records: Path, out: Path, source: str, mode: str, decision: time):
    if mode not in {"events", "snapshots"} or decision.tzinfo is not None or not source.strip():
        raise ValueError("Provide a source, valid input mode and local decision time")
    sessions = session_dates(calendar)
    with publish_directory(out) as stage:
        raw = stage.parent / "daily.csv"
        with raw.open("w", newline="", encoding="utf-8") as stream, (stage / "changes.csv").open(
                "w", newline="", encoding="utf-8") as events:
            daily, changes = csv.writer(stream), csv.writer(events)
            daily.writerow(["date", "symbol"])
            changes.writerow(["date", "symbol", "action", "available_at"])
            rebuild(sessions, dated_changes(records, sessions, decision, mode), mode, daily, changes)

        with duckdb.connect() as db:
            schema = {"date": "DATE", "symbol": "VARCHAR"}
            db.read_csv(str(raw), header=True, columns=schema).create_view("daily")
            db.read_csv(str(stage / "changes.csv"), header=True, columns={
                **schema, "action": "VARCHAR", "available_at": "TIMESTAMP"
            }).create_view("changes")
            db.sql("SELECT * FROM daily ORDER BY date, symbol").write_parquet(
                str(stage / "members.parquet"), compression="zstd")
            db.sql("""
                WITH held AS (
                    SELECT year(date) AS yr, symbol, min(date) AS first_active,
                           max(date) AS last_active, count(*) AS active_days
                    FROM daily GROUP BY 1, 2
                ), moves AS (
                    SELECT year(date) AS yr, symbol, countif(action='add') AS additions,
                           countif(action='remove') AS removals
                    FROM changes GROUP BY 1, 2
                )
                SELECT yr AS year, symbol, first_active, last_active, coalesce(active_days,0) AS active_days,
                       coalesce(additions,0) AS additions, coalesce(removals,0) AS removals
                FROM held FULL JOIN moves USING (yr, symbol) ORDER BY yr, symbol
            """).write_csv(str(stage / "annual.csv"), header=True)
            rows, symbols = db.execute("SELECT count(*), count(DISTINCT symbol) FROM daily").fetchone()
        hashes = {}
        for name, path in [("calendar", calendar), ("records", records), ("members", stage / "members.parquet")]:
            with path.open("rb") as stream:
                hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
        result = dict(source=source, mode=mode, decision_time=str(decision), timezone="Asia/Shanghai",
                      start=str(min(sessions)), end=str(max(sessions)), sessions=len(sessions),
                      member_days=rows, distinct_symbols=symbols, sha256=hashes, output=str(out.resolve()))
        (stage / "manifest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
