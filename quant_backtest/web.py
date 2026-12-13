"""Loopback-only web interface for the local daily engines."""
import argparse
from hashlib import sha256
import json
import re
import webbrowser
from datetime import date, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from uuid import uuid4

import duckdb

from .data import publish_directory
from .audit import audit
from .coverage import inspect_market
from .comparison import compare_runs, market_evidence
from .engine import Settings, backtest
from .v0_market import digest, run_market

STATIC = Path(__file__).with_name("static")
ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript")}
SAMPLES = ("stress", "jan", "feb")
BUSY = Lock()


def encode(value):
    return json.dumps(value, default=str, ensure_ascii=False).encode()


class Workspace:
    def __init__(self, root):
        self.source = root / "runs/joinquant-v0"
        self.results = root / "runs/web"
        self.demo = root / "data/demo"
        self.universes = root / "data/universes"
        self.markets = root / "data/markets"

    def research_data(self):
        found = {}
        for path in sorted(self.markets.glob("*/manifest.json")):
            folder = path.parent
            if folder.name.startswith(".") or folder.resolve().parent != self.markets.resolve():
                continue
            try:
                files = [path, folder / "market.parquet", folder / "valuations.parquet"]
                extras = [folder / "dividends.csv", folder / "factors.csv"]
                if not all(f.is_file() for f in files) or any(f.is_symlink() for f in files + extras):
                    continue
                spec = json.loads(path.read_bytes())
                if spec.get("schema") != "v0-market-1" or spec.get("source_format") != "jq-market-1":
                    continue
                days = spec["sessions"]
                if not isinstance(days, list) or not days or days != sorted(set(days)):
                    continue
                for day in days:
                    if date.fromisoformat(day).isoformat() != day:
                        raise ValueError("无效交易日")
                hashes = {"manifest": digest(path)}
                hashes.update({f.stem: digest(f) for f in extras if f.is_file()})
                key = "research-" + sha256(encode(hashes)).hexdigest()
                found[key] = dict(directory=folder.name, sessions=days, hashes=hashes)
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                continue
        return found

    def market_path(self, name):
        if name in SAMPLES:
            return self.source / ("market-" + name), None
        dataset = self.research_data().get(name)
        if not dataset:
            raise ValueError("行情版本不存在或已变更，请刷新工作台")
        return self.markets / dataset["directory"], dataset

    def pools(self):
        """Server-side allowlist. A changed manifest receives a new identifier."""
        pools = {}
        for manifest in sorted(self.universes.glob("*/manifest.json")):
            folder = manifest.parent
            if folder.name.startswith(".") or folder.resolve().parent != self.universes.resolve():
                continue
            try:
                if manifest.is_symlink() or (folder / "members.parquet").is_symlink():
                    continue
                info = json.loads(manifest.read_bytes())
                fields = {k: info[k] for k in ("source", "start", "end", "decision_time")}
                if not all(isinstance(v, str) for v in fields.values()):
                    continue
                issue = ""
                if info["timezone"] != "Asia/Shanghai" or fields["decision_time"] > "09:00:00":
                    issue = "V0 需使用 09:00 或更早可知的股票池"
                elif not (folder / "members.parquet").is_file():
                    issue = "缺少成分文件"
                pools[digest(manifest)] = dict(fields, directory=folder.name, issue=issue)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return pools

    def catalog(self, datasets=None):
        samples = {}
        for name in SAMPLES:
            path = self.source / f"market-{name}/manifest.json"
            if path.is_file():
                samples[name] = json.loads(path.read_bytes())["sessions"]
        if (self.demo / "calendar.parquet").is_file():
            with duckdb.connect() as db:
                samples["demo"] = [str(row[0]) for row in db.execute(
                    "SELECT date FROM read_parquet(?) ORDER BY date",
                    [str(self.demo / "calendar.parquet")]).fetchall()]
        if datasets is None:
            datasets = self.research_data()
        samples.update({k: v["sessions"] for k, v in datasets.items()})
        return samples

    def history(self):
        items = []
        for path in sorted(self.results.glob("*/info.json"), reverse=True):
            if re.fullmatch("[0-9]{14}-[0-9a-f]{12}", path.parent.name):
                items.append(json.loads(path.read_bytes()))
        for name in SAMPLES:
            path = self.source / f"standalone-{name}/summary.json"
            if path.is_file():
                summary = json.loads(path.read_bytes())
                summary.pop("output", None)
                items.append(dict(id=name, sample=name, summary=summary))
        return items

    def read(self, key):
        info = next((i for i in self.history() if i["id"] == key), None)
        if not info:
            raise ValueError("运行记录不存在，请刷新页面")
        path = self.source / f"standalone-{key}" if key in SAMPLES else self.results / key / "result"
        expected = info["summary"].get("ledger_sha256")
        if expected and digest(path / "ledger.jsonl") != expected:
            raise ValueError("账本已变更，与运行时哈希不一致")
        with (path / "ledger.jsonl").open(encoding="utf8") as ledger:
            days = [json.loads(line) for line in ledger]
        if len(days) != info["summary"]["days"]:
            raise ValueError("账本天数与摘要不符")
        return dict(info, days=days)

    def compare(self, params):
        if not isinstance(params, dict) or not all(isinstance(params.get(k), str) for k in ("left", "right")):
            raise ValueError("请选择两次运行")
        if params["left"] == params["right"]:
            raise ValueError("请选择两条不同的历史记录")
        left, right = self.read(params["left"]), self.read(params["right"])
        report = compare_runs(left, right)
        pairs = {(d["date"], d[k]) for d in report["first"]
                 for k in ("left_code", "right_code") if d.get(k)}
        report["evidence"] = {}
        if pairs and left["sample"] != "demo":
            for side, run in (("left", left), ("right", right)):
                try:
                    market, _ = self.market_path(run["sample"])
                    report["evidence"][side] = market_evidence(run, market, pairs)
                except (ValueError, KeyError, OSError, duckdb.Error) as exc:
                    report["evidence"][side] = dict(error=str(exc))
        return report

    def reconcile(self, key):
        info = next((i for i in self.history() if i["id"] == key), None)
        if not info or info["sample"] == "demo":
            raise ValueError("请选择小市值 V0 的运行记录")
        if info.get("pool"):
            raise ValueError("自定义股票池实验不能作为全市场 V0 基准验收")
        market, _ = self.market_path(info["sample"])
        calendar = json.loads((market / "manifest.json").read_bytes())["sessions"]
        research = self.source.parents[2] / "0-1"
        files = list((research / "research").glob(f"jq_v0_{calendar[0]}_{calendar[-1]}_*.jsonl"))
        if len(files) != 1:
            raise ValueError(f"该区间需要唯一的聚宽原始导出，找到 {len(files)} 份")
        result = self.source / f"standalone-{key}" if key in SAMPLES else self.results / key / "result"
        return audit(files[0], research / "joinquant_smallcap_v0.py", market, result)

    def run(self, params, *, inspect_only=False):
        if not isinstance(params, dict):
            raise ValueError("参数格式错误")
        name, start, end, cash = (params.get(k) for k in ("sample", "start", "end", "cash"))
        if not all(isinstance(x, str) for x in (name, start, end, cash)):
            raise ValueError("请填写完整的回测参数")
        calendar = self.catalog().get(name, [])
        if start not in calendar or end not in calendar or start > end:
            raise ValueError("请选择同一数据区间内有效的起止交易日")
        if not inspect_only and (not re.fullmatch(r"\d{1,10}(\.\d{1,2})?", cash) or not 0 < Decimal(cash) <= 10**9):
            raise ValueError("初始资金应大于零且不超过 10 亿元，最多两位小数")
        now = datetime.now()
        key = now.strftime("%Y%m%d%H%M%S-") + uuid4().hex[:12]
        info = dict(id=key, sample=name, created=now.isoformat(timespec="seconds"))
        pool_id = params.get("pool", "")
        universe = None
        if not isinstance(pool_id, str):
            raise ValueError("股票池标识不合法")
        if pool_id:
            pool = self.pools().get(pool_id)
            if not pool or name == "demo":
                raise ValueError("股票池不存在、已变更或不适用于当前策略")
            if pool["issue"]:
                raise ValueError(pool["issue"])
            if not pool["start"] <= start <= end <= pool["end"]:
                raise ValueError("所选区间超出股票池覆盖范围")
            universe = self.universes / pool["directory"]
            info["pool"] = pool_id
        if name != "demo":
            market, dataset = self.market_path(name)
            actions = {}
            if name == "stress":
                actions = dict(dividends=self.source / "bs-stock-actions/dividends.csv",
                               factors=self.source / "jq-post-pairs.csv")
            if dataset:
                info["research"] = dataset["directory"]
                actions = {k: market / (k + ".csv") for k in ("dividends", "factors") if k in dataset["hashes"]}
            if inspect_only:
                report = inspect_market(market, start=start, end=end, universe=universe)
                if "dividends" not in actions:
                    report["warnings"].append("未附公司行动文件，请核实区间是否有分红送转")
                elif "factors" not in actions:
                    report["warnings"].append("未附复权因子，将使用公司行动中的参考价")
                return report
        elif inspect_only:
            raise ValueError("合成示例不支持 V0 行情检查")
        with publish_directory(self.results / key) as stage:
            out = stage / "result"
            if name == "demo":
                fast, slow = params.get("fast"), params.get("slow")
                if not (type(fast) is type(slow) is int and 1 <= fast < slow <= len(calendar)):
                    raise ValueError("均线周期需满足 1 ≤ 短周期 < 长周期 ≤ 样本交易日数")
                info.update(fast=fast, slow=slow)
                settings = Settings("demo.stock", date.fromisoformat(start), date.fromisoformat(end),
                                    cash=Decimal(cash), fast=fast, slow=slow)
                summary = self.run_demo(out, settings)
            else:
                summary = run_market(market, out, Decimal(cash),
                                     start=start, end=end, universe=universe, **actions)
                if dataset and any(summary["sha256"].get(k) != v for k, v in dataset["hashes"].items()):
                    raise ValueError("行情文件已变更，请刷新工作台")
                if pool_id and summary["sha256"]["universe"] != pool_id:
                    raise ValueError("股票池版本发生变化，请刷新页面")
                summary.pop("output")
            info["summary"] = summary
            (out / "summary.json").write_bytes(encode(summary))
            (stage / "info.json").write_bytes(encode(info))
        return self.read(key)

    def run_demo(self, out, settings):
        s, equity, orders = backtest(self.demo, settings)
        out.mkdir()
        by_date = {o["date"]: dict(o, security=settings.symbol, fee=o["fees"]) for o in orders}
        with (out / "ledger.jsonl").open("wb") as stream:
            for e in equity:
                day = e["date"]
                positions = {}
                if e["shares"]:
                    positions[settings.symbol] = dict(total_amount=e["shares"], price=e["close"],
                                                      value=e["shares"] * e["close"])
                stream.write(encode(dict(date=day, total_value=e["equity"], available_cash=e["cash"],
                                         positions=positions, requests=[by_date[day]] if day in by_date else [])) + b"\n")
        return dict(start=settings.start, end=settings.end, days=len(equity), initial_cash=settings.cash,
                    closing_equity=s["final_equity"], fees=s["total_fees"], net_return=s["net_return"],
                    max_drawdown=s["max_drawdown"], requests=len(orders), fills=sum(bool(o["filled"]) for o in orders),
                    snapshot=s["snapshot"])


class Handler(BaseHTTPRequestHandler):
    def reply(self, data, status=200, mime="application/json"):
        body = data if isinstance(data, bytes) else encode(data)
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(body)

    def handle_request(self):
        address = "127.0.0.1:" + str(self.server.server_port)
        if self.headers.get("Host") != address or self.headers.get("Origin", "http://" + address) != "http://" + address:
            return self.reply({"error": "仅限本机访问"}, 403)
        ws = self.server.workspace
        try:
            if self.command == "POST":
                size = int(self.headers.get("Content-Length", 0))
                if self.path not in ("/run", "/inspect", "/compare") or self.headers.get_content_type() != "application/json" or not 0 < size <= 2048:
                    return self.reply({"error": "请求格式错误"}, 400)
                params = json.loads(self.rfile.read(size))
                if not BUSY.acquire(False):
                    return self.reply({"error": "引擎正在运行，请稍后重试"}, 409)
                try:
                    if self.path == "/compare":
                        result = ws.compare(params)
                    else:
                        result = ws.run(params, inspect_only=self.path == "/inspect")
                finally:
                    BUSY.release()
                return self.reply(result)
            if self.path in ASSETS:
                file, mime = ASSETS[self.path]
                return self.reply((STATIC / file).read_bytes(), mime=mime)
            if self.path == "/catalog":
                datasets = ws.research_data()
                return self.reply(dict(samples=ws.catalog(datasets), history=ws.history(), pools=ws.pools(),
                                       research={k: v["directory"] for k, v in datasets.items()}))
            if self.path.startswith("/runs/"):
                return self.reply(ws.read(self.path[6:]))
            if self.path.startswith("/audit/"):
                return self.reply(ws.reconcile(self.path[7:]))
            self.reply({"error": "页面不存在"}, 404)
        except (ValueError, OSError, duckdb.Error, ArithmeticError, KeyError) as exc:
            self.reply({"error": str(exc)}, 400)

    do_GET = do_POST = handle_request


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.workspace = Workspace(Path.cwd())
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
