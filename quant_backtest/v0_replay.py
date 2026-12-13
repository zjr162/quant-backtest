"""Replay the small-cap V0 using its observed universe order and market inputs."""
from collections import defaultdict
from contextlib import ExitStack
from copy import copy
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

from .data import publish_directory, read_csv_rows
from .engine import LOT, STAMP_CHANGE, cents
from .reference import reference_records


ZERO = Decimal(0)
COMMISSION = Decimal("0.0003")
MIN_FEE = Decimal(5)
HALF_SPREAD = Decimal("0.00123")
TOLERANCE = Decimal("0.00000001")


def number(value, label):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Missing or invalid {label}: {value}")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"Invalid {label}: {value}") from exc
    if not result.is_finite():
        raise ValueError(f"Non-finite {label}: {value}")
    return result


def rank_candidates(row):
    if "universe" in row["input_errors"] or not row.get("universe"):
        raise ValueError(f"Missing valuation universe on {row['date']}")
    caps = {}
    for code, st, cap, pb in row["universe"]:
        if type(st) is not bool:
            raise ValueError(f"Unknown ST status for {code} on {row['date']}")
        if not st and cap is not None and pb is not None and pb > 0:
            caps[code] = cap
    ranked = sorted(caps, key=lambda code: (caps[code], code))[:120]
    differences = []
    for i in range(max(len(ranked), len(row["candidates"]))):
        local = ranked[i] if i < len(ranked) else None
        observed = row["candidates"][i] if i < len(row["candidates"]) else None
        if local != observed:
            differences.append(dict(date=row["date"], rank=i+1, local=local, reference=observed,
                                    local_cap=caps.get(local), reference_cap=caps.get(observed)))
    return ranked, differences


def minute_closes(path, days):
    """Use the exact close and, when complete, the first five minutes of volume."""
    times = {day + f" 09:{minute}:00" for day in days for minute in range(31, 36)}
    prices = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        if not {"time", "code", "close"}.issubset(rows.fieldnames or []):
            raise ValueError("Minute CSV requires time,code,close")
        for row in rows:
            if row["time"] not in times:
                continue
            key = (row["time"][:10] + " 09:35:00", row["code"])
            bars = prices.setdefault(key, {})
            if row["time"] in bars:
                raise ValueError(f"Duplicate minute bar: {row['time']} {row['code']}")
            bars[row["time"]] = row
    return prices


def decision_inputs(row, prices):
    quotes = {}
    differences = []
    checked = 0
    for code, observed in row["decision_quotes"].items():
        quote = quotes[code] = observed.copy()
        if type(quote["paused"]) is not bool:
            raise ValueError(f"Unknown suspension state on {row['date']} for {code}")
        if quote["paused"]:
            continue
        for field in ("low_limit", "high_limit", "last_price"):
            quote[field] = number(observed[field], f"{code} {field}")
        if prices is None:
            continue
        key = (row["trade_at"], code)
        bars = prices.get(key, {})
        price = number(bars.get(row["trade_at"], {}).get("close"), f"minute close {key}")
        if len(bars) == 5 and "volume" in bars[row["trade_at"]]:
            volumes = [number(bar["volume"], f"volume {key}") for bar in bars.values()]
            if min(volumes) < 0:
                raise ValueError(f"Negative minute volume: {key}")
            quote["opening_volume"] = sum(volumes)
        if price <= 0:
            raise ValueError(f"Nonpositive minute close: {key}")
        if price != quote["last_price"]:
            differences.append(dict(date=row["date"], security=code, request=None, field="last_price",
                                    reference=quote["last_price"], local=price))
        quote["last_price"] = price
        checked += 1
    return quotes, checked, differences


def execute(cash, shares, sellable, quote, operation, target, protection, day):
    """Price and size one immediate V0 request given the local account state."""
    ref = number(quote["last_price"], "decision price")
    if ref <= 0:
        raise ValueError("Decision price must be positive")
    if operation == "order_target":
        if target != 0:
            raise ValueError("V0 uses order_target only for liquidation")
        requested = -shares
    else:
        # Truncate the target-value change toward zero in whole lots.
        requested = int((target - shares * ref) / (ref * LOT)) * LOT
    buying = requested > 0
    sign = 1 if buying else -1
    price = cents(ref * (1 + sign * HALF_SPREAD))
    price = max(quote["low_limit"], min(quote["high_limit"], price))
    if requested == 0:
        status, filled = "below_lot", 0
    elif buying and quote.get("opening_volume") == 0:
        status, filled = "canceled_no_volume", 0
    elif (buying and price > protection) or (not buying and price < protection):
        status, filled = "protection", 0
    elif buying:
        affordable = min((cash - MIN_FEE) / price, cash / (price * (1 + COMMISSION)))
        filled = min(requested, max(0, int(affordable / LOT)) * LOT)
        status = "filled" if filled == requested else ("partial_cash" if filled else "insufficient_cash")
    else:
        filled = -min(-requested, sellable)
        status = "filled" if filled == requested else ("partial_sellable" if filled else "not_sellable")
    notional = abs(filled) * price
    fee = max(MIN_FEE, notional * COMMISSION) if filled else ZERO
    if filled < 0:
        fee += notional * (Decimal("0.001") if day < STAMP_CHANGE else Decimal("0.0005"))
    return dict(requested=requested, filled=filled, price=price if filled else None, fee=fee,
                status=status, cash_before=cash, cash_after=cash - filled * price - fee)


def load_dividends(path, days):
    events = defaultdict(dict)
    fields = {"date", "symbol", "net_per_share", "reference_price", "source"}
    for row in read_csv_rows(path, fields):
        day, code = row["date"], row["symbol"]
        if day not in days or not code or code in events[day] or not (row["source"] or "").strip():
            raise ValueError(f"Invalid or duplicate dividend on {day} for {code}")
        if row.get("unsupported"):
            events[day][code] = dict(unsupported=row["unsupported"])
            continue
        net = number(row["net_per_share"], "net dividend")
        reference = number(row["reference_price"], "ex-dividend reference")
        bonus = number(row.get("bonus_per_share", 0), "bonus shares")
        conversion = number(row.get("conversion_per_share", 0), "capitalization shares")
        if min(net, bonus, conversion) < 0 or reference <= 0:
            raise ValueError(f"Invalid dividend on {day} for {code}")
        if bonus + conversion and row.get("listing_date") != day:
            raise ValueError(f"Expected same-day listing on {day} for {code}")
        gross = number(row["gross"], "gross dividend") if row.get("gross") else None
        if gross is not None and gross < net:
            raise ValueError(f"Gross dividend below net on {day} for {code}")
        events[day][code] = dict(net_per_share=net, reference_price=reference, source=row["source"],
                                 bonus_per_share=bonus, conversion_per_share=conversion, gross=gross)
    return events


def load_factors(path):
    factors = {}
    for row in read_csv_rows(path, {"time", "code", "factor"}):
        day = date.fromisoformat(row["time"]).isoformat()
        key = day, row["code"]
        factor = number(row["factor"], f"adjustment factor {key}")
        if factor <= 0 or not row["code"] or key in factors:
            raise ValueError(f"Invalid or duplicate adjustment factor: {key}")
        factors[key] = factor
    return factors


class Account:
    def __init__(self, initial):
        self.cash = number(initial["available_cash"], "initial cash")
        self.equity = number(initial["total_value"], "initial equity")
        if initial["positions"] or self.cash <= 0 or self.equity != self.cash:
            raise ValueError("V0 reference replay currently supports a positive, cash-only start")
        self.shares = {}
        self.closing_prices = {}
        self.avg_cost = {}

    def session(self, day, candidates, quotes, prices_at_close, dividends=None, *, factors=None, previous=None):
        """Commit balances together only after prices and all corporate actions validate."""
        working = copy(self)
        working.shares = self.shares.copy()
        working.avg_cost = self.avg_cost.copy()
        result = working._session(day, candidates, quotes, prices_at_close, dividends, factors, previous)
        self.cash, self.equity = working.cash, working.equity
        self.shares, self.closing_prices = working.shares, working.closing_prices
        self.avg_cost = working.avg_cost
        return result

    def _session(self, day, candidates, quotes, prices_at_close, dividends, factors, previous):
        """Only candidates, decision quotes and settled account state enter the order loop."""
        if len(candidates) != len(set(candidates)):
            raise ValueError(f"Duplicate candidates on {day}")
        credits = {}
        for code, event in (dividends or {}).items():
            if code not in self.shares:
                continue
            if event.get("unsupported"):
                raise ValueError(f"Unsupported action on {day} for {code}: {event['unsupported']}")
            shares = self.shares[code]
            credit = shares * event["net_per_share"]
            bonus = shares * event.get("bonus_per_share", ZERO)
            conversion = shares * event.get("conversion_per_share", ZERO)
            if bonus != int(bonus) or conversion != int(conversion):
                raise ValueError(f"Fractional share allocation on {day} for {code}")
            new_shares = shares + int(bonus + conversion)
            mark = event["reference_price"]
            prior = self.closing_prices[code]
            details = dict(event)
            if factors is not None:
                try:
                    old = factors[previous, code]
                    new = factors[day.isoformat(), code]
                except KeyError as exc:
                    raise ValueError(f"Missing dividend adjustment factor: {exc}") from exc
                mark = cents(prior * old / new)
                details.update(previous_factor=old, current_factor=new)
            adjustment = new_shares * mark - shares * prior
            credits[code] = dict(**details, shares=shares, cash=credit, valuation_change=adjustment,
                                 opening_mark=mark, bonus_shares=int(bonus), conversion_shares=int(conversion),
                                 shares_after=new_shares)
            self.shares[code] = new_shares
            if code in self.avg_cost and event.get("gross") is not None:
                self.avg_cost[code] = (self.avg_cost[code] - event["gross"]) * shares / new_shares
            else:
                # Older cash files may supply only net cash, which cannot determine cost basis.
                self.avg_cost.pop(code, None)
            self.cash += credit
            self.equity += credit + adjustment
        size = self.equity / 30
        before = self.cash
        sellable = self.shares.copy()
        opening_sellable = sellable.copy()
        opening_shares = self.shares.copy()
        opening_cost = self.avg_cost.copy()
        blocked_exits = {}
        skipped_trims = []
        requests = []
        choices = set(candidates)

        def block_reason(code):
            quote = quotes[code]
            if quote["paused"]:
                return "paused"
            if quote["last_price"] >= quote["high_limit"]:
                return "upper_limit"
            if quote["last_price"] <= quote["low_limit"]:
                return "lower_limit"
            return None

        def submit(code, operation, target, multiplier):
            quote = quotes[code]
            protection = quote["last_price"] * multiplier
            result = execute(self.cash, self.shares.get(code, 0), sellable.get(code, 0),
                             quote, operation, target, protection, day)
            self.cash = result["cash_after"]
            change = result["filled"]
            if change:
                prior_shares = self.shares.get(code, 0)
                self.shares[code] = prior_shares + change
                if change > 0 and (not prior_shares or code in self.avg_cost):
                    prior_basis = self.avg_cost.get(code, ZERO) * prior_shares
                    self.avg_cost[code] = (prior_basis + result["price"] * change) / self.shares[code]
                if not self.shares[code]:
                    del self.shares[code]
                    self.avg_cost.pop(code, None)
                if change < 0:
                    sellable[code] += change
            requests.append(dict(security=code, operation=operation, target=target, protection=protection, **result))

        for code in list(self.shares):
            if code in choices:
                continue
            reason = block_reason(code)
            if reason:
                blocked_exits[code] = reason
                continue
            submit(code, "order_target", ZERO, Decimal("0.99"))
        for index, code in enumerate(candidates):
            if self.cash < size:
                for remaining in candidates[index:]:
                    if sellable.get(remaining, 0) and not block_reason(remaining):
                        value = self.shares[remaining] * quotes[remaining]["last_price"]
                        if value > Decimal("1.2") * size:
                            skipped_trims.append(remaining)
                break
            if block_reason(code):
                continue
            value = self.shares.get(code, 0) * quotes[code]["last_price"]
            if value < Decimal("0.8") * size:
                submit(code, "order_target_value", size, Decimal("1.01"))
            elif value > Decimal("1.2") * size:
                submit(code, "order_target_value", size, Decimal("0.99"))

        positions = {}
        for code, shares in self.shares.items():
            close = number(prices_at_close[code], f"{day} {code} closing price")
            if close <= 0:
                raise ValueError(f"Invalid closing price on {day} for {code}")
            positions[code] = dict(total_amount=shares, closeable_amount=sellable.get(code, 0),
                                   price=close, value=shares * close, avg_cost=self.avg_cost.get(code))
        marked = sum((p["value"] for p in positions.values()), ZERO)
        self.equity = marked + self.cash
        self.closing_prices = {code: position["price"] for code, position in positions.items()}
        return dict(date=day.isoformat(), target_position_value=size, starting_cash=before,
                    dividends=credits, opening_cost=opening_cost,
                    opening_shares=opening_shares, opening_sellable=opening_sellable,
                    blocked_exits=blocked_exits, skipped_trims=skipped_trims,
                    requests=requests, positions=positions, positions_value=marked,
                    available_cash=self.cash, total_value=self.equity)


def compare_session(local, reference):
    """Yield discrepancies in evaluation order, with raw reference and local values."""
    date_text = reference["date"]

    def compare(field, observed, computed, code=None, ordinal=None):
        if isinstance(observed, (Decimal, int)) and isinstance(computed, (Decimal, int)):
            matches = abs(observed - computed) <= TOLERANCE
        else:
            matches = observed == computed
        if not matches:
            yield dict(date=date_text, security=code, request=ordinal, field=field,
                       reference=observed, local=computed)

    yield from compare("target_position_value", reference["target_position_value"], local["target_position_value"])
    yield from compare("cash_before_trading", reference["before_trade"]["available_cash"], local["starting_cash"])
    observed_positions = reference["before_trade"]["positions"]
    for code in sorted(set(observed_positions).union(local["opening_shares"])):
        for field, balances in (("total_amount", local["opening_shares"]),
                                ("closeable_amount", local["opening_sellable"])):
            expected = balances.get(code, 0)
            observed = observed_positions[code][field] if code in observed_positions else 0
            yield from compare("before_trade." + field, observed, expected, code)
        if code in local["opening_cost"] and code in observed_positions:
            yield from compare("before_trade.avg_cost", observed_positions[code]["avg_cost"],
                               local["opening_cost"][code], code)
    orders = {o["order_id"]: o for o in reference["orders"]}
    if len(orders) != len(reference["orders"]):
        raise ValueError(f"Duplicate platform order ID on {date_text}")
    fills = defaultdict(list)
    for trade in reference["trades"]:
        fills[trade["order_id"]].append(trade)
    seen = set()
    for i, (observed, computed) in enumerate(zip(reference["requests"], local["requests"]), 1):
        code = observed["security"]
        yield from compare("request_time", observed["time"], reference["trade_at"], code, i)
        for field in ("security", "operation", "target", "cash_before"):
            yield from compare(field, observed[field], computed[field], code, i)
        price = number(observed["style"].removeprefix("MarketOrderStyle: _limit_price="), "protection price")
        yield from compare("protection", price, computed["protection"], code, i)
        canceled = computed["status"] == "canceled_no_volume"
        yield from compare("returned_order", observed["returned_order"], canceled or computed["filled"] != 0, code, i)
        if observed["returned_order"]:
            order_id = observed["result"]["order_id"]
            if order_id in seen:
                raise ValueError(f"Duplicate request for platform order {order_id} on {date_text}")
            seen.add(order_id)
            if order_id not in orders:
                raise ValueError(f"Missing platform order {order_id} on {date_text}")
            order = orders[order_id]
            yield from compare("order_time", order["add_time"], reference["trade_at"], code, i)
            sign = 1 if order["is_buy"] else -1
            yield from compare("order_security", order["security"], computed["security"], code, i)
            yield from compare("order_shares", sign * order["amount"], computed["requested"], code, i)
            yield from compare("filled_shares", sign * order["filled"], computed["filled"], code, i)
            yield from compare("order_price", order["price"], ZERO if canceled else computed["price"], code, i)
            if canceled:
                yield from compare("order_status", order["status"], "canceled", code, i)
            yield from compare("order_charge", order["commission"], computed["fee"], code, i)
            trades = fills.get(order_id, [])
            yield from compare("trade_count", len(trades), int(computed["filled"] != 0), code, i)
            if len(trades) == 1:
                yield from compare("trade_time", trades[0]["time"], reference["trade_at"], code, i)
                yield from compare("trade_security", trades[0]["security"], computed["security"], code, i)
                yield from compare("trade_shares", sign * trades[0]["amount"], computed["filled"], code, i)
                yield from compare("trade_price", trades[0]["price"], computed["price"], code, i)
        yield from compare("cash_after", observed["cash_after"], computed["cash_after"], code, i)
    actual, calculated = reference["requests"], local["requests"]
    common = min(len(actual), len(calculated))
    if len(actual) != len(calculated):
        a = actual[common]["security"] if common < len(actual) else None
        b = calculated[common]["security"] if common < len(calculated) else None
        yield from compare("request_security", a, b, a or b, common + 1)
    yield from compare("unlinked_platform_orders", sorted(orders.keys() - seen), [])
    yield from compare("unlinked_platform_trades", sorted(fills.keys() - seen), [])
    observed_account = reference["close_account"]
    for code in sorted(set(observed_account["positions"]).union(local["positions"])):
        actual_position = observed_account["positions"].get(code, {})
        local_position = local["positions"].get(code, {})
        for field in ("total_amount", "closeable_amount", "price", "value"):
            yield from compare(field, actual_position.get(field), local_position.get(field), code)
        if local_position.get("avg_cost") is not None:
            yield from compare("avg_cost", actual_position.get("avg_cost"), local_position["avg_cost"], code)
    for field in ("available_cash", "positions_value", "total_value"):
        yield from compare(field, observed_account[field], local[field])


def replay_reference(path: Path, strategy: Path | None = None, out: Path | None = None,
                     minute_bars: Path | None = None, rank_locally: bool = False, dividends: Path | None = None,
                     *, audit_all: bool = False, factors: Path | None = None):
    """Compare an independently funded portfolio against a complete V0 observer export."""
    summary = dict(days=0, requests=0, fills=0, canceled_no_volume=0, fees=ZERO,
                   blocked_exits=0, skipped_trims=0, first_difference=None, cost_checks=0, missing_costs=0,
                   reference=str(path.resolve()), strategy_hash_checked=strategy is not None,
                   quote_source="observer.decision_quotes.last_price", candidate_source="observer.candidates")
    prices = None
    events = {}
    factor_data = None
    if factors is not None:
        if dividends is None:
            raise ValueError("--factors requires --dividends")
        factor_data = load_factors(factors)
        summary["factor_file"] = str(factors.resolve())
    previous = None
    if audit_all:
        summary.update(difference_counts={}, divergent_days=0)
    if rank_locally:
        summary.update(candidate_source="previous_market_cap,code", rank_differences=[])
    with ExitStack() as stack:
        if out is not None:
            stage = stack.enter_context(publish_directory(out))
            ledger = stack.enter_context((stage / "ledger.jsonl").open("w", encoding="utf-8"))
        for row in reference_records(path, strategy):
            if row["type"] == "run":
                if row.get("run_params", {}).get("frequency") != "day":
                    raise ValueError("Expected a daily V0 reference")
                if minute_bars is not None:
                    prices = minute_closes(minute_bars, row["expected_days"])
                    summary.update(quote_source="09:35:00 close", minute_bars=str(minute_bars.resolve()),
                                   quotes_checked=0, opening_volume_checked=0)
                account = Account(row["initial_account"])
                if dividends is not None:
                    events = load_dividends(dividends, row["expected_days"])
                    summary.update(dividend_file=str(dividends.resolve()), dividend_cash=ZERO, dividend_count=0)
                summary.update(source_sha256=row["source_sha256"], initial_cash=account.cash,
                               expected_days=len(row["expected_days"]))
            elif row["type"] == "day" and (audit_all or summary["first_difference"] is None):
                day = row["date"]
                if row.get("trade_at") != day + " 09:35:00" or "daily_bars" in row["input_errors"]:
                    raise ValueError(f"Missing required execution or closing data on {day}")
                try:
                    closes = {bar["code"]: bar["close"] for bar in row["daily_bars"]}
                    if len(closes) != len(row["daily_bars"]):
                        raise ValueError(f"Duplicate daily bar on {day}")
                    candidates = row["candidates"]
                    if rank_locally:
                        candidates, differences = rank_candidates(row)
                        summary["rank_differences"].extend(differences)
                    quotes, checked, discrepancies = decision_inputs(row, prices)
                    if prices is not None:
                        summary["quotes_checked"] += checked
                        summary["opening_volume_checked"] += sum("opening_volume" in q for q in quotes.values())
                    local = account.session(date.fromisoformat(day), candidates, quotes, closes, events.get(day),
                                            factors=factor_data, previous=previous)
                    previous = day
                    if dividends is not None:
                        summary["dividend_count"] += len(local["dividends"])
                        summary["dividend_cash"] += sum(d["cash"] for d in local["dividends"].values())
                    if audit_all:
                        discrepancies.extend(compare_session(local, row))
                        local["differences"] = discrepancies
                        counts = summary["difference_counts"]
                        for item in discrepancies:
                            field = item["field"]
                            counts[field] = counts.get(field, 0) + 1
                        summary["divergent_days"] += bool(discrepancies)
                    elif not discrepancies:
                        first = next(compare_session(local, row), None)
                        if first:
                            discrepancies.append(first)
                    difference = discrepancies[0] if discrepancies else None
                except KeyError as exc:
                    raise ValueError(f"Missing reference input on {day}: {exc}") from exc
                if difference:
                    difference["closing_equity_difference"] = local["total_value"] - row["close_account"]["total_value"]
                if summary["first_difference"] is None:
                    summary["first_difference"] = difference
                summary["days"] += 1
                observed_open = row["before_trade"]["positions"]
                observed_close = row["close_account"]["positions"]
                checked_costs = len(local["opening_cost"].keys() & observed_open.keys())
                checked_costs += len(account.avg_cost.keys() & observed_close.keys())
                summary["cost_checks"] += checked_costs
                summary["missing_costs"] += len(observed_open) + len(observed_close) - checked_costs
                summary["requests"] += len(local["requests"])
                summary["blocked_exits"] += len(local["blocked_exits"])
                summary["skipped_trims"] += len(local["skipped_trims"])
                summary["fills"] += sum(r["filled"] != 0 for r in local["requests"])
                summary["canceled_no_volume"] += sum(r["status"] == "canceled_no_volume" for r in local["requests"])
                summary["fees"] += sum(r["fee"] for r in local["requests"])
                summary.update(last_replayed_day=day, closing_cash=account.cash, closing_equity=account.equity)
                if out is not None:
                    ledger.write(json.dumps(local, default=str, ensure_ascii=False) + "\n")
        summary["execution_matched"] = summary["first_difference"] is None
        if summary.get("rank_differences"):
            first = summary["rank_differences"][0]
            if not summary["first_difference"] or first["date"] <= summary["first_difference"]["date"]:
                summary["execution_difference"] = summary["first_difference"]
                summary["first_difference"] = dict(first, field="candidate_rank", security=first["local"])
        summary["matched"] = summary["first_difference"] is None
        if out is not None:
            summary["output"] = str(out.resolve())
            (stage / "summary.json").write_text(json.dumps(summary, indent=2, default=str) + "\n", encoding="utf-8")
    return summary
