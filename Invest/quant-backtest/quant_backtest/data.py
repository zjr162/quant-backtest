import csv
import hashlib
import json
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb


BAR_TYPES = {
    "date": "DATE",
    "symbol": "VARCHAR",
    "open": "DECIMAL(18,4)",
    "high": "DECIMAL(18,4)",
    "low": "DECIMAL(18,4)",
    "close": "DECIMAL(18,4)",
    "preclose": "DECIMAL(18,4)",
    "volume": "BIGINT",
    "amount": "DECIMAL(24,4)",
    "is_trading": "BOOLEAN",
    "is_st": "BOOLEAN",
    "lower_limit": "DECIMAL(18,4)",
    "upper_limit": "DECIMAL(18,4)",
    "available_at": "TIMESTAMP",
}
REQUIRED_FIELDS = set(BAR_TYPES) - {"preclose", "lower_limit", "upper_limit"}


@contextmanager
def publish_directory(destination: Path):
    """Publish a complete directory in one rename and keep existing snapshots intact."""
    if destination.exists():
        raise FileExistsError(f"Output already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".staging-", dir=destination.parent) as work:
        stage = Path(work) / "complete"
        stage.mkdir()
        yield stage
        stage.rename(destination)


def create_snapshot(
    destination: Path,
    sessions: Iterable[date | str],
    bars: Iterable[Mapping],
    source: Mapping,
) -> dict:
    with publish_directory(destination) as stage:
        calendar_csv = stage.parent / "calendar.csv"
        bars_csv = stage.parent / "bars.csv"
        with calendar_csv.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["date"])
            for session in sessions:
                writer.writerow([session])
        with bars_csv.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=BAR_TYPES)
            writer.writeheader()
            for row in bars:
                missing = REQUIRED_FIELDS - row.keys()
                if missing:
                    raise ValueError(f"Missing daily fields: {', '.join(sorted(missing))}")
                available_at = datetime.fromisoformat(str(row["available_at"]))
                if available_at.tzinfo is not None:
                    raise ValueError("available_at must be a local Asia/Shanghai timestamp without offset")
                writer.writerow({**row, "available_at": available_at})

        with duckdb.connect() as db:
            db.read_csv(str(calendar_csv), header=True, columns={"date": "DATE"}).create_view("calendar")
            db.read_csv(str(bars_csv), header=True, columns=BAR_TYPES).create_view("bars")
            session_count, first, last = db.execute(
                "SELECT count(*), min(date), max(date) FROM calendar"
            ).fetchall()[0]
            if not session_count or first is None or db.execute(
                "SELECT date FROM calendar GROUP BY date HAVING count(*) > 1 OR date IS NULL LIMIT 1"
            ).fetchall():
                raise ValueError("Calendar must have unique, non-empty trading dates")
            duplicate = db.execute("""
                SELECT date, symbol FROM bars GROUP BY date, symbol HAVING count(*) > 1 LIMIT 1
            """).fetchall()
            if duplicate:
                raise ValueError(f"Duplicate daily bar: {duplicate[0]}")
            invalid = db.execute("""
                SELECT b.date, b.symbol FROM bars b LEFT JOIN calendar c ON b.date = c.date
                WHERE c.date IS NULL OR b.symbol IS NULL OR trim(b.symbol) = ''
                   OR b.available_at IS NULL OR b.available_at < b.date + INTERVAL '15 hours'
                   OR b.open IS NULL OR b.close IS NULL OR b.high IS NULL OR b.low IS NULL
                   OR b.low <= 0 OR b.high < greatest(b.open, b.close)
                   OR b.low > least(b.open, b.close) OR b.preclose <= 0
                   OR b.volume IS NULL OR b.amount IS NULL OR b.volume < 0 OR b.amount < 0
                   OR b.is_trading IS NULL OR b.is_st IS NULL
                   OR (NOT b.is_trading AND (b.volume <> 0 OR b.amount <> 0))
                   OR (b.lower_limit IS NULL) <> (b.upper_limit IS NULL)
                   OR b.lower_limit <= 0 OR b.lower_limit >= b.upper_limit
                LIMIT 1
            """).fetchall()
            if invalid:
                raise ValueError(f"Invalid daily bar or missing calendar date: {invalid[0]}")
            count = db.execute("SELECT count(*) FROM bars").fetchall()[0][0]
            if not count:
                raise ValueError("Snapshot has no bars")
            for table in ("calendar", "bars"):
                order = "date" if table == "calendar" else "symbol, date"
                db.sql(f"SELECT * FROM {table} ORDER BY {order}").write_parquet(
                    str(stage / f"{table}.parquet"), compression="zstd"
                )

        hashes = {}
        for path in sorted(stage.glob("*.parquet")):
            with path.open("rb") as stream:
                hashes[path.name] = hashlib.file_digest(stream, "sha256").hexdigest()
        manifest = {
            "schema_version": 1,
            "source": dict(source),
            "timezone": "Asia/Shanghai",
            "calendar_start": first.isoformat(),
            "calendar_end": last.isoformat(),
            "sessions": session_count,
            "daily_bars": count,
            "sha256": hashes,
        }
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def read_csv_rows(path: Path, required: set[str]):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        names = reader.fieldnames or []
        if len(set(names)) != len(names) or required - set(names):
            raise ValueError(f"Invalid CSV header in {path}. Required fields: {', '.join(sorted(required))}")
        yield from reader


class History:
    def __init__(self, db, decision_at: datetime):
        self._db = db
        self.decision_at = decision_at

    def closes(self, symbol: str, count: int, *, traded_only: bool = True) -> list[tuple]:
        if count < 1:
            raise ValueError("count must be positive")
        rows = self._db.execute("""
            SELECT date, close FROM bars
            WHERE symbol = ? AND date <= ? AND available_at <= ?
              AND (is_trading OR NOT ?)
            ORDER BY date DESC LIMIT ?
        """, [symbol, self.decision_at.date(), self.decision_at, traded_only, count]).fetchall()
        return rows[::-1]
