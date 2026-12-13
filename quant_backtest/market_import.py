"""Validate the account-independent JoinQuant Research stream before publication."""
import csv
from datetime import date
import gzip
import json
from math import isfinite
from pathlib import Path

import duckdb

from .data import publish_directory
from .universe import session_dates
from .v0_market import TABLES, digest, write_snapshot


def numeric(v):
    return type(v) in (float, int) and isfinite(v)


def session(row, day, previous, required, vw, mw, coverage):
    if row["day"] != day or row["previous"] != previous:
        raise ValueError(f"交易日链不连续 {day}")
    pool = []
    seen = set()
    for code, st, cap, pb in row["universe"]:
        if (not isinstance(code, str) or not code or code in seen or type(st) is not bool
                or any(v is not None and not numeric(v) for v in (cap, pb))):
            raise ValueError(f"证券或估值异常 {day} {code}")
        seen.add(code)
        vw.writerow([day, previous, code, st, cap, pb])
        if not st and cap is not None and pb is not None and pb > 0:
            pool.append((cap, code))
    if len(pool) < 120:
        raise ValueError(f"候选不足 120 只 {day}")
    if coverage == "listed":
        required.update(seen)
        today = seen
    else:
        cutoff = sorted(pool)[119][0]
        required.update(code for cap, code in pool if cap <= cutoff)
        today = required
    times = [f"{day} 09:{minute}:00" for minute in range(31, 36)]
    quotes = set()
    count = 0
    for code, paused, low, high, close, bars in row["quotes"]:
        if (code in quotes or type(paused) is not bool or not numeric(close) or close <= 0
                or not isinstance(bars, list) or (paused and bars)):
            raise ValueError(f"日行情异常 {day} {code}")
        quotes.add(code)
        volume = last = None
        if not paused:
            if [b[0] for b in bars] != times:
                raise ValueError(f"开盘五分钟不完整 {day} {code}")
            last = bars[-1][1]
            if (not all(numeric(v) for v in (low, high, last)) or not 0 <= low <= last <= high
                    or last <= 0 or any(type(v) is not int or v < 0 for _, _, v in bars)):
                raise ValueError(f"决策报价或成交量异常 {day} {code}")
            volume = sum(v for _, _, v in bars)
            count += 1
        mw.writerow([day, code, paused, low, high, last, volume, close])
    if not today <= quotes:
        raise ValueError(f"缺少当前或历史候选行情 {day} {sorted(today - quotes)[:5]}")
    return count


def read_part(path, days, required, vw, mw, expected_coverage):
    with gzip.open(path, "rt", encoding="utf8") as stream:
        header = json.loads(next(stream))
        coverage = header.get("coverage", "cumulative_top120_with_ties")
        if coverage not in ("listed", "cumulative_top120_with_ties"):
            raise ValueError("未知行情覆盖范围")
        if expected_coverage and expected_coverage != coverage:
            raise ValueError("行情分区覆盖口径不一致")
        sessions, previous = header["sessions"], header["previous"]
        dates = [previous, *sessions]
        if (header["schema"] != "jq-market-1" or not isinstance(sessions, list) or not sessions
                or dates != sorted(set(dates)) or any(date.fromisoformat(d).isoformat() != d for d in dates)):
            raise ValueError("行情文件版本或交易日历异常")
        if days and previous != days[-1]:
            raise ValueError(f"行情分区不连续 {sessions[0]} 的前一交易日为 {previous}，已导入至 {days[-1]}")
        count = 0
        for day in sessions:
            count += session(json.loads(next(stream)), day, previous, required, vw, mw, coverage)
            previous = day
        if json.loads(next(stream)) != {"complete": len(sessions)} or next(stream, None) is not None:
            raise ValueError("行情尾记录错误")
    days.extend(sessions)
    return coverage, dict(start=sessions[0], end=sessions[-1], previous=header["previous"],
                          days=len(sessions), volume_observations=count, sha256=digest(path))


def import_market(source: Path, out: Path, *, parts=(), calendar=None):
    days, partitions, required = [], [], set()
    coverage = None
    try:
        with publish_directory(out) as stage:
            with (stage.parent / "valuations.csv").open("w", newline="", encoding="utf8") as vf, (
                    stage.parent / "market.csv").open("w", newline="", encoding="utf8") as mf:
                vw, mw = csv.writer(vf), csv.writer(mf)
                vw.writerow(TABLES["valuations"])
                mw.writerow(TABLES["market"])
                for path in (source, *parts):
                    coverage, report = read_part(path, days, required, vw, mw, coverage)
                    partitions.append(report)
            count = sum(p["volume_observations"] for p in partitions)
            metadata = dict(source_format="jq-market-1", coverage=coverage, partitions=partitions)
            if len(partitions) == 1:
                metadata["source_sha256"] = partitions[0]["sha256"]
            if calendar is not None:
                expected = [d.isoformat() for d in session_dates(calendar)]
                if expected != days:
                    raise ValueError(f"外部交易日历不匹配 {sorted(set(expected) ^ set(days))[:5]}")
                metadata["calendar_sha256"] = digest(calendar)
            with duckdb.connect() as db:
                hashes = write_snapshot(stage, db, days, count, **metadata)
    except (StopIteration, EOFError, KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError(f"行情导出不完整或字段无效 {exc}") from exc
    return dict(days=len(days), symbols=len(required), volume_observations=count, partitions=len(partitions),
                output=str(out.resolve()), sha256=hashes)
