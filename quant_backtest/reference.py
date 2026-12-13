"""Read the ordered JSONL envelope produced by the JoinQuant V0 observer."""
import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path


def reference_records(path: Path, strategy: Path | None = None):
    """Yield the observer's records in order, checking completeness at EOF."""
    expected_hash = hashlib.sha256(strategy.read_bytes()).hexdigest() if strategy else None
    calendar = []
    digest = None
    days = 0
    ended = False
    with path.open(encoding="utf-8-sig") as stream:
        for line_no, line in enumerate(stream, 1):
            try:
                row = json.loads(line, parse_float=Decimal)
            except ValueError as error:
                raise ValueError(f"Invalid JSON at line {line_no}: {error}") from error
            if not isinstance(row, dict):
                raise ValueError(f"Expected a record at line {line_no}")
            kind = row.get("type")
            if line_no == 1:
                if kind != "run" or type(row.get("schema_version")) is not int or row["schema_version"] != 1:
                    raise ValueError("Missing or unsupported run header")
                digest = row.get("source_sha256")
                if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise ValueError("Invalid source_sha256")
                if expected_hash is not None and digest != expected_hash:
                    raise ValueError("Source strategy SHA-256 mismatch")
                calendar = row.get("expected_days")
                if not isinstance(calendar, list) or not calendar or not all(isinstance(d, str) for d in calendar):
                    raise ValueError("Missing expected trading days")
                if any(date.fromisoformat(d).isoformat() != d for d in calendar) or calendar != sorted(set(calendar)):
                    raise ValueError("Expected trading days must be unique ISO dates in ascending order")
            elif ended:
                raise ValueError(f"Extra record after end at line {line_no}")
            elif kind == "day":
                if days >= len(calendar) or row.get("date") != calendar[days]:
                    raise ValueError(f"Unexpected trading day at line {line_no}: {row.get('date')}")
                for field in ("requests", "orders", "trades"):
                    if not isinstance(row.get(field), list):
                        raise ValueError(f"Missing {field} list on {calendar[days]}")
                if not isinstance(row.get("input_errors"), dict):
                    raise ValueError(f"Missing input_errors on {calendar[days]}")
                days += 1
            elif kind == "end":
                if (type(row.get("days_written")) is not int or days != len(calendar)
                        or row["days_written"] != days or row.get("last_day") != calendar[-1]):
                    raise ValueError("End record does not match the trading-day coverage")
                ended = True
            else:
                raise ValueError(f"Unexpected record type at line {line_no}: {kind}")
            yield row
    if not ended:
        raise ValueError(f"Incomplete reference: read {days} day records and no end record")


def inspect_reference(path: Path, strategy: Path | None = None) -> dict:
    """Verify file integrity and report the observer's data gaps separately."""
    totals = dict(requests=0, orders=0, trades=0)
    gaps = {}
    for row in reference_records(path, strategy):
        if row["type"] == "run":
            header = row
        elif row["type"] == "day":
            for field in totals:
                totals[field] += len(row[field])
            issues = dict(row["input_errors"])
            if not row.get("trade_at"):
                issues["trade_at"] = "Trading callback was not observed"
            if issues:
                gaps[row["date"]] = issues
    calendar = header["expected_days"]
    return dict(first_day=calendar[0], last_day=calendar[-1], days=len(calendar), source_sha256=header["source_sha256"],
                source_checked=strategy is not None, input_gaps=gaps, **totals)
