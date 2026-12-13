"""Compare a completed independent V0 ledger to a verified JoinQuant export."""
from collections import Counter
from decimal import Decimal
from itertools import zip_longest
import json

import duckdb

from .reference import reference_records
from .v0_market import digest
from .v0_replay import compare_session, TOLERANCE


def amounts(record, keys):
    for key in keys:
        if record[key] is not None:
            value = Decimal(str(record[key]))
            if not value.is_finite():
                raise ValueError(f"Invalid ledger amount: {key}")
            record[key] = value


def restore(local):
    if set(local["opening_cost"]) != set(local["opening_shares"]) or any(
            v is None for v in local["opening_cost"].values()):
        raise ValueError(f"缺少开盘持仓成本 {local['date']}")
    amounts(local, ("target_position_value", "starting_cash", "available_cash", "positions_value", "total_value"))
    for req in local["requests"]:
        amounts(req, ("target", "protection", "cash_before", "cash_after", "price", "fee"))
    amounts(local["opening_cost"], local["opening_cost"])
    for position in local["positions"].values():
        if position.get("avg_cost") is None:
            raise ValueError(f"缺少收盘持仓成本 {local['date']}")
        amounts(position, ("avg_cost", "price", "value"))


def rank_differences(local, ref, local_caps):
    day = ref["date"]
    caps = {code: cap for code, st, cap, pb in ref["universe"] if not st and pb is not None and pb > 0}
    reference_set, local_set = set(ref["candidates"]), set(local["candidates"])
    if len(reference_set) != len(ref["candidates"]) or len(local_set) != len(local["candidates"]):
        raise ValueError(f"候选重复 {day}")
    # A tie at rank 120 can change the set even if the two symbols at that
    # specific rank are both retained (a rotation of three or more symbols).
    removed = reference_set - local_set
    added = local_set - reference_set
    boundary_caps = {caps.get(a) for a in removed if caps.get(a) is not None and caps[a] == local_caps.get(a)}
    boundary_caps &= {caps.get(b) for b in added if caps.get(b) == local_caps.get(b)}
    for rank, (a, b) in enumerate(zip_longest(ref["candidates"], local["candidates"]), 1):
        if a != b:
            tied = caps.get(a) is not None and caps[a] == caps.get(b) == local_caps.get(a) == local_caps.get(b)
            yield dict(date=day, stage="rank", rank=rank, field="candidate", reference=a, local=b,
                       tied=tied, reference_cap=caps.get(a), local_cap=local_caps.get(b),
                       reference_cap_for_local=caps.get(b), local_cap_for_reference=local_caps.get(a),
                       crosses_cutoff=tied and caps[a] in boundary_caps,
                       reference_only=a in removed, local_only=b in added)


def differences(local, ref, quotes, local_caps):
    day = ref["date"]
    yield from rank_differences(local, ref, local_caps)
    for code, expected in sorted(ref["decision_quotes"].items()):
        actual = quotes.get(code, {})
        fields = ("paused",) if expected["paused"] else ("paused", "last_price", "low_limit", "high_limit")
        for field in fields:
            if expected[field] is None:
                raise ValueError(f"缺少聚宽报价字段 {day} {code} {field}")
            if expected[field] != actual.get(field):
                yield dict(date=day, stage="quote", security=code, field=field,
                           reference=expected[field], local=actual.get(field))
    for diff in compare_session(local, ref):
        yield dict(diff, stage="trade" if diff["request"] or diff["field"].startswith("unlinked") else "account")


def audit(trace, strategy, market, result):
    try:
        return _audit(trace, strategy, market, result)
    except (KeyError, TypeError, StopIteration, ArithmeticError) as exc:
        raise ValueError(f"对账数据缺失或格式无效 {exc}") from exc


def _audit(trace, strategy, market, result):
    summary = json.loads((result / "summary.json").read_bytes())
    if "ledger_sha256" in summary and digest(result / "ledger.jsonl") != summary["ledger_sha256"]:
        raise ValueError("账本哈希与运行摘要不符")
    if "universe" in summary or "universe" in summary["sha256"]:
        raise ValueError("自定义股票池实验不能作为全市场 V0 基准验收")
    manifest = market / "manifest.json"
    spec = json.loads(manifest.read_bytes())
    parquet = market / "market.parquet"
    valuations = market / "valuations.parquet"
    if (digest(manifest) != summary["sha256"]["manifest"] or
            digest(valuations) != spec["sha256"]["valuations.parquet"] or
            digest(parquet) != spec["sha256"]["market.parquet"] or spec["decision_time"] != "09:35:00"):
        raise ValueError("行情快照与本次运行版本不符")
    records = reference_records(trace, strategy)
    header = next(records)
    calendar = header["expected_days"]
    if (calendar != spec["sessions"] or
            (summary["start"], summary["end"], summary["days"]) != (calendar[0], calendar[-1], len(calendar))):
        raise ValueError("请使用完整样本区间与聚宽对账")
    initial = header["initial_account"]
    if (initial["positions"] or initial["total_value"] != Decimal(summary["initial_cash"]) or
            initial["available_cash"] != initial["total_value"] or header["run_params"]["frequency"] != "day"):
        raise ValueError(f"聚宽基准要求空仓日线，初始资金 {initial['total_value']} 元")
    counts = Counter(rank=0, quote=0, trade=0, account=0)
    examples = []
    first = {}
    rank_days = []
    requests = fills = prices = tied = changed_sets = 0
    largest = Decimal(0)
    with duckdb.connect() as db, (result / "ledger.jsonl").open(encoding="utf8") as ledger:
        cap_db = db.cursor()
        db.execute("""
            SELECT day, list(struct_pack(code := code, paused := paused, last_price := last_price,
                                         low_limit := low_limit, high_limit := high_limit))
            FROM read_parquet(?) GROUP BY day ORDER BY day
        """, [str(parquet)])
        days = (r for r in records if r["type"] == "day")
        for ref, line in zip(days, ledger, strict=True):
            day = ref["date"]
            local = json.loads(line, parse_float=Decimal)
            batch = db.fetchone()
            if not batch or str(batch[0]) != day or local["date"] != day:
                raise ValueError(f"交易日不一致 {day}")
            if (ref["input_errors"] or ref["trade_at"] != day + " 09:35:00" or
                    ref["selection_at"] != day + " 09:00:00" or ref["close_at"] != day + " 15:30:00"):
                raise ValueError(f"聚宽输入异常或回调时间不符 {day} {ref['input_errors']}")
            quotes = {q["code"]: q for q in batch[1]}
            required = set(ref["candidates"]) | ref["before_trade"]["positions"].keys()
            if len(quotes) != len(batch[1]) or not required <= ref["decision_quotes"].keys():
                raise ValueError(f"报价重复或覆盖不完整 {day}")
            restore(local)
            requests += len(local["requests"])
            fills += sum(bool(r["filled"]) for r in local["requests"])
            prices += sum(not q["paused"] for q in ref["decision_quotes"].values())
            changed_sets += set(local["candidates"]) != set(ref["candidates"])
            delta = local["total_value"] - ref["close_account"]["total_value"]
            largest = max(largest, abs(delta))
            local_caps = {}
            if ref["candidates"] != local["candidates"]:
                local_caps = {code: Decimal(str(cap)) for code, cap in cap_db.execute("""
                    SELECT code, market_cap FROM read_parquet(?)
                    WHERE day = ? AND NOT is_st AND pb > 0 AND market_cap IS NOT NULL
                """, [str(valuations), day]).fetchall()}
            daily = list(differences(local, ref, quotes, local_caps))
            ranks = [d for d in daily if d["stage"] == "rank"]
            if ranks:
                rank_days.append(dict(date=day, ranks=[d["rank"] for d in ranks],
                                      crosses_cutoff=any(d["crosses_cutoff"] for d in ranks),
                                      reference_only=sorted(set(ref["candidates"]) - set(local["candidates"])),
                                      local_only=sorted(set(local["candidates"]) - set(ref["candidates"])),
                                      trade_differences=sum(d["stage"] == "trade" for d in daily),
                                      account_differences=sum(d["stage"] == "account" for d in daily),
                                      closing_delta=delta))
            for diff in daily:
                diff["closing_delta"] = delta
                counts[diff["stage"]] += 1
                tied += diff.get("tied", False)
                first.setdefault(diff["stage"], diff)
                if len(examples) < 100:
                    examples.append(diff)
        if db.fetchone():
            raise ValueError("行情包含多余交易日")
    if (requests != summary["requests"] or fills != summary["fills"] or
            local["total_value"] != Decimal(summary["closing_equity"])):
        raise ValueError("账本与运行摘要不符")
    return dict(days=len(calendar), counts=counts, first=first, examples=examples, rank_days=rank_days,
                requests=requests, fills=fills, prices=prices, tied=tied, changed_sets=changed_sets,
                max_abs_delta=largest, final_delta=delta, tolerance=TOLERANCE,
                matched=not any(counts.values()), reference_sha256=digest(trace),
                strategy_sha256=header["source_sha256"], ledger_sha256=digest(result / "ledger.jsonl"))
