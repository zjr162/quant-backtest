# 回测方法与验收

[项目入口](../README.md) · [系统架构](architecture.md) · [部署与运行](deployment.md)

## 当前样本的研究问题

在一只沪市股票和一个指数的固定样本上，复核收盘信号是否在下一交易日成交，现金、持仓、费用和净值是否能从订单流水复算，并检查策略收益能否与合理基准对读。软件可在 Windows 与 Docker 产生一致输出，这属于部署验证。策略表现由下列对照及其数据口径评价。

| 实验项 | 当前设置 |
| --- | --- |
| 数据区间 | 2024-01-02 至 2024-03-29，58 个交易日，116 条股票与指数日线 |
| 交易标的和市场基准 | 浦发银行 `sh.600000`，上证指数 `sh.000001` |
| 决策和可成交时间 | 交易日 21:00 读取可用收盘价，下一交易日开盘尝试撮合 |
| 策略 | 最近 5 个与 20 个可交易日收盘均线。快线高于慢线时持有，否则空仓。 |
| 初始资金和建仓比例 | 100,000 元。建仓请求以决策时点净值的 95% 计算并按 100 股取整，实际成交受开盘资金约束。 |
| 成本假设 | 佣金万分之三，每笔最低 5 元，滑点万分之五。2024 年样本卖出印花税万分之五。 |
| 期末处理 | 按最后一个交易日收盘价估值，继续持有的股票保留在期末账面 |

样本从正式区间第一天开始取数，因此前 19 个交易日处于预热。均线策略的三笔成交依次为 1 月 30 日买入、3 月 14 日卖出、3 月 28 日买入。期末资金和持仓见 `equity.csv`，逐笔费用和成交价见 `orders.csv`。复现命令见[真实日线运行步骤](deployment.md#使用真实日线)。

## 对照标准

| 模型 | 期末权益 | 区间收益 | 最大回撤 | 比较用途 |
| --- | ---: | ---: | ---: | --- |
| 浦发银行 5/20 日均线 | 100,979.59 元 | +0.98% | 3.99% | 包含该样本的策略、成本及空仓时间 |
| 浦发银行买入并持有 | 107,693.73 元 | +7.69% | 3.52% | 用同一标的、资金、建仓比例、成本和期末估值口径评价择时效果 |
| 上证指数 | — | +2.66% | — | 以上证指数区间首尾收盘价计算价格涨幅，参照同期市场表现 |

买入并持有在 1 月 2 日收盘后提交建仓请求，1 月 3 日开盘撮合并持有到期末。首版 CLI 的 `--benchmark` 生成指数价格基准。买入并持有可使用下文的策略回调复算。该季度的策略收益低于两个对照。正式策略评价应使用预热历史，将各策略和对照的评价起点对齐，并使用多标的、多年份和预先划定的样本外区间。

## 指标定义

| 指标 | 计算口径 |
| --- | --- |
| `net_return` | 期末账户净值 ÷ 初始资金 − 1 |
| `benchmark_return` | 区间末日基准收盘价 ÷ 区间内首个可用基准收盘价 − 1。末日基准不可用时为空。 |
| `max_drawdown` | 以初始资金为初始峰值，计算逐日净值相对历史峰值的最大跌幅 |
| `total_fees` | 模型实际计入的佣金与印花税之和。滑点体现在成交价中。 |
| `turnover_over_average_equity` | 买卖成交金额的绝对值之和 ÷ 区间平均每日账户净值 |
| `unfilled_share_ratio` | 1 − 累计已成交股数的绝对值之和 ÷ 累计请求股数的绝对值之和。分母只含已进入撮合的订单。 |

## 工程验收

- 对固定样本手算一买一卖，核对信号日与成交日、整手、费用、现金和期末净值。
- 在决策时间之后发布某日行情，该记录应在下一次有资格读取时才进入历史。修改未来区间的数据，既有决策前缀的订单与净值应保持一致。
- 核对停牌、开盘价触及涨跌停、现金不足、持仓跨日时昨收参照变化、重复主键和历史税率生效日。
- 同一数据快照与参数应在受支持的运行环境得到相同摘要、净值与订单输出。策略验收另按交易约束和对照基准评价。

### 用聚宽小市值 V0 建立日线对照样本

首次对账使用 2012-01-04 至 2012-01-13、初始资金 100,000 元、按天回测。保留 V0 原有的选股、委托顺序、09:35 回调和平台交易设置。首个窗口用于核对正常成交和不足一手的委托，长样本还需单独覆盖除权、停牌、退市和历史规则变化。

从本仓库根目录运行以下命令可生成一个能直接粘贴到聚宽策略编辑器的 Python 文件。第一个参数指向原版 V0，第二个参数使用新的输出文件名。

```powershell
./.venv/Scripts/python.exe tools/joinquant/prepare_v0.py ../0-1/joinquant_smallcap_v0.py runs/joinquant-v0/jq_v0_reference.py
```

在聚宽新建 Python 3 策略，粘贴生成文件全文，按上述设置运行完整回测。在「研究」文件区下载日志末行 `JQREF END` 指定的 `.jsonl` 文件。日志中的 `data_errors` 会列出额外数据查询失败的原因。文件首行记录参数、原策略文件校验值、期初资产及应有交易日，末行记录已写交易日数。

每个交易日保存盘前股票及 ST 状态、用于复算排名的上一交易日估值、实际候选顺序、调仓时可见的报价与账户、按提交顺序排列的委托请求、平台订单与成交、收盘持仓及账户总资产。收盘后批量读取候选股和持仓股的未复权日线，供核对实际决策报价与开盘价。平台可选字段缺失时保留空值。

下载后，从仓库根目录执行 `./.venv/Scripts/python.exe -m quant_backtest inspect-reference <导出文件> --strategy ../0-1/joinquant_smallcap_v0.py`。程序校验原策略文件的 SHA-256、首尾记录、交易日顺序及数量，分别统计委托请求、平台订单、成交记录。数据查询出错或缺少交易回调的日期列在 `input_gaps` 中。此检查用于验收文件结构，后续仍需逐笔核对交易行为。

先用相同候选顺序和报价复算委托、成交及现金，再用估值与 ST 状态独立复算选股。比较时保留首个分歧的日期、代码和两侧原始值。历史 Wind 指数成分另按生效日和当时可知时间核验；年度调入调出表由逐次变更汇总。

### 独立运行小市值 V0

从聚宽观察文件提取一次市场快照，再单独运行策略。以下命令从仓库根目录执行，输出目录需为新路径。

```powershell
./.venv/Scripts/python.exe -m quant_backtest extract-v0-market trace.jsonl --minute-bars minutes.csv --out data/v0-market
./.venv/Scripts/python.exe -m quant_backtest run-v0 --data data/v0-market --initial 100000 --dividends runs/actions/dividends.csv --factors factors.csv --out runs/v0-local
```

首步需要完整观察文件，保留盘前 ST、上一交易日市值及 PB、停牌、涨跌停价、独立分钟报价、开盘五分钟累计成交量（覆盖时）和未复权收盘价。第二步只需快照和适用的公司行动文件。无公司行动时可省略后两个数据选项。提取的行情范围限于观察文件覆盖的证券，调仓或变更资金导致需要额外报价时，程序将报告缺失日期和代码。

运行时校验文件哈希，用 DuckDB 在每日非 ST 且 PB 为正的证券中按市值、代码升序选前 120 只。按输入资金空仓启动，输出 summary.json 和 ledger.jsonl。后者记录每天的本地候选顺序、交易前股数与成本、公司行动、委托、收盘持仓、现金与资产。收益及回撤按初始资金和每日收盘资产计算。以聚宽账户验证时仍需单独检查候选并列顺序。

### 从聚宽研究独立准备行情

在聚宽研究 Python 3 新单元格运行 [export_market.py](../tools/joinquant/export_market.py) 全文，默认取 2012-01-04 至 2012-01-13。脚本只查询市场数据。请先用短窗口核实数据权限和额度。成功后通过输出链接下载 `jq_market_*.jsonl.gz`。若运行中断，文件可能仍存在，导入器会拒绝不完整的数据。当前本地合成测试通过，真实研究端兼容性待实测。

从前一交易日的上市名单和估值、当日 ST 状态选取小市值证券。每日行情范围为从样本起点至当日曾进入前 120 的证券，含边界同市值者。由此可以继续跟踪调出后仍持有的股票。导入要求每只非停牌证券有 09:31 至 09:35 五根分钟线。撮合使用最后一根收盘价和五根成交量之和，日收盘价只用于收盘估值。盘前 ST 和历史日行情的交易状态是否与回测现场一致，仍需用原始观察文件对账。

```powershell
./.venv/Scripts/python.exe -m quant_backtest import-v0-market jq_market_sample.jsonl.gz --out data/research-jan
./.venv/Scripts/python.exe -m quant_backtest run-v0 --data data/research-jan --initial 100000 --out runs/research-jan
./.venv/Scripts/python.exe -m quant_backtest audit-v0 --trace trace.jsonl --strategy ../0-1/joinquant_smallcap_v0.py --market data/research-jan --result runs/research-jan
```

将压缩包和观察文件替换为实际路径。仅最后一步需要观察文件。其他区间另备公司行动与复权因子，分段从空仓启动的结果不能直接拼接为连续净值。若需工作台识别导入结果，输出目录请使用 `data/markets/版本名`，见[工作台说明](../README.md#检查行情并使用研究导出)。

### 分月导出和合并独立行情

在同一次研究调用中用 `export_market('2011-12-30', '2012-01-13', monthly=True)` 分月输出，默认模式会跨月保留此前入选过的证券。单独发起两次导出会重置累计名单，可能缺少前月调出后的持仓报价。请按实际日期依次传入文件，每个后续分区使用一次 `--part`。

```powershell
./.venv/Scripts/python.exe -m quant_backtest import-v0-market dec.jsonl.gz --part jan.jsonl.gz --calendar sessions.csv --out data/research-cross-year-v1
```

可选的外部日历 CSV 需包含升序、无重复的 `date` 列，精确覆盖导入区间。省略时只能验证文件内部的交易日链，无法识别所有分区同时遗漏的真实交易日。导入拒绝倒序、重叠、前交易日断链和覆盖口径切换。所有分区通过后发布一个连续快照，在 manifest 中记录分区边界和文件哈希，统一运行一次账户。替换分区时生成新版本目录，旧版保留可复跑。不同版本之间不共用续跑前缀。

### 运行前按年检查行情

```powershell
./.venv/Scripts/python.exe -m quant_backtest inspect-v0-market --data data/research-cross-year-v1 --calendar sessions.csv
```

可选 `--universe`、`--start`、`--end`，选股口径与 run-v0 相同。按年统计快照交易日、上市证券、候选证券及候选证券日、停牌、缺市值或 PB、非停牌候选缺开盘成交量等。外部日历须与预期区间一致。日期或候选报价存在明确缺口时返回 2，报告列出前 20 个报价异常的日期、证券、排名、原因。校验失败返回 1。返回 0 时仍须阅读 warnings。未提供外部日历无法证明全年完整，未知成交量不按零处理。成分调出后实际仍持有的证券、公司行动和因子须在账户运行时继续检查。

预检还会跟踪前一天入选、当天调出的证券，穿过停牌和触及涨跌停的日期，直到重新入选、首次可交易或首次缺报价。`potential_exit_gaps` 列出可能缺少退出行情的证券、调出日和首个缺口。未实际买过的证券也可能列在其中，因此这些提示不计入硬错误，最终以实际持仓和账户日志为准。

### 分段续跑同一行情快照

可先保存前段完整结果，再用 `--resume` 在新目录生成包含历史账本的累计结果。以下示例沿用同一套 2015 年压力样本、分红和复权因子。

```powershell
$root = 'runs/joinquant-v0'
$inputs = @('--data', "$root/market-stress", '--initial', '100000', '--dividends', "$root/bs-stock-actions/dividends.csv", '--factors', "$root/jq-post-pairs.csv")
./.venv/Scripts/python.exe -m quant_backtest run-v0 @inputs --end 2015-06-30 --out runs/through-june
./.venv/Scripts/python.exe -m quant_backtest run-v0 @inputs --resume runs/through-june --out runs/through-july
```

若指定 `--start`，两次命令需使用同一个起点。前段必须已成功发布且早于目标结束日。保持本金、行情、可选股票池、公司行动、因子和引擎版本一致。程序校验原账本哈希，恢复收盘现金、持仓顺序、成本与未复权收盘价，从前段逐日资产和委托重算峰值、回撤与费用，再处理后续交易日。未带引擎与账本哈希的旧版本需重新生成前段。当前仅支持同一快照扩展结束日期，不能跨不同快照拼接，不能使用中断时的临时目录。

### 动态股票池实验

先按[历史股票池约定](data-contract.md#历史股票池)生成每日成分。V0 在上海时间 09:00 选股，09:35 发单。建池时指定 `--decision 09:00`，不能使用 09:00 以后才可知的成分。证券代码须与行情完全一致。实验命令如下，区间涉及公司行动时还要提供适用的分红、送转及复权因子文件。

```powershell
./.venv/Scripts/python.exe -m quant_backtest run-v0 --data data/research-jan --initial 100000 --universe runs/demo-pool --out runs/pool-jan
```

引擎校验成分哈希和交易日覆盖，只在当天有效的成分内执行非 ST、正 PB 和市值排名。调出后的持仓仍需报价，停牌或涨跌停会保留仓位并记录退出受阻原因。运行摘要注明股票池来源、可知时刻上限和哈希。自定义池结果不参与全市场 V0 的聚宽验收。

默认导出的全市场小市值候选行情可能不足以换池。在研究端可将脚本末行改成 `export_market('2012-01-04', '2012-01-13', full_market=True)`，按前一交易日上市名单分批取行情。该选项增加数据用量，建议先在有权限的短窗口验证。导入器按每日导出名单核对报价完整性，无法独立证明名单本身无遗漏。退市等原因导致持仓缺少报价时会停止运行，不能据此推断退市清算价格。

### 对已保存的账本做聚宽对账

报告的 `rank_days` 按日列出名次差异、两边独有的候选、并列是否改变入选集合、当日交易与账户差异数及收盘资产差。只有聚宽和本地的对应证券均满足资格且四个市值相等才标为同市值并列。交易与账户差异只描述同日观测，不能直接归因于排名。

工作台选择完整 V0 样本、初始资金 100000 元，运行后点「聚宽对账」。本机需保留相邻目录 `../0-1/joinquant_smallcap_v0.py` 和 `../0-1/research/jq_v0_起始日_末交易日_时间戳.jsonl`。同区间有多份导出时，用命令明确指定。

```powershell
./.venv/Scripts/python.exe -m quant_backtest audit-v0 --trace trace.jsonl --strategy ../0-1/joinquant_smallcap_v0.py --market data/v0-market --result runs/v0-local
```

对账读取落盘账本，验证策略哈希、交易日、回调、初始账户和对应的行情快照。分别报告候选名次、快照中的 09:35 报价、委托成交、账户持仓四阶段差异。金额容差为 1e-8，收盘差额为本地减聚宽。报告含各阶段首差、前 100 处明细及文件哈希。全部通过退出 0，有差异（含并列名次）退出 2，输入校验失败退出 1。报价只核对聚宽观察到的证券，停牌时仅比停牌标识。当前快照的部分字段取自聚宽观察文件，同源核验无法替代独立行情验证。

### 用分钟报价重放日线 V0

在仓库根目录运行，替换本机文件路径。两个回测窗口分别以各自的初始资金启动。

```powershell
./.venv/Scripts/python.exe -m quant_backtest replay-v0 <导出文件> --strategy ../0-1/joinquant_smallcap_v0.py --minute-bars <分钟CSV> --rank-locally --out runs/v0-check
```

默认使用导出的候选顺序和决策报价。加 `--rank-locally` 后，以导出的盘前 ST 状态、前一交易日市值和 PB 重新选股，同市值按代码升序。加 `--minute-bars` 后，读取聚宽未复权 1 分钟 CSV 的 `time,code,close`，只采用当天标记为 `09:35:00` 的收盘价。未停牌标的缺价或分钟键重复即报错。停牌、涨跌停价和收盘估值仍来自导出。成交按报价加减 0.123% 取分，佣金万三最低 5 元，2012 年卖出另收千一。当前只对短窗内单次成交或未返回订单的场景做过实测。

`--out` 指向新目录，生成逐日账本 `ledger.jsonl` 和摘要 `summary.json`。出现排名差异时继续用本地排名交易，查看 `rank_differences` 及 `execution_matched`。出现报价、委托或账户差异时止于该日，记录当日资产差额。任一差异均使 `matched` 为假。

分钟文件有当日 09:31 至 09:35 全部五条记录且含 volume 时，整手买单在累计量为零时记为已返回订单并撤单，现金和手续费均无变化。此规则来自 2015 年 6 至 7 月的 28 张撤单，其他时段与卖单需另验。缺少部分分钟仍可核对报价，比较摘要的 opening_volume_checked 与 quotes_checked 可查覆盖差距。

可选 `--dividends cash.csv` 接收列 `date,symbol,net_per_share,reference_price,source`。每股净额乘登记日股数计入现金。送转另填 `bonus_per_share,conversion_per_share,listing_date`，分别为每股送股、每股转增及新增股上市日期。用新股数乘盘前估值减去旧股数乘前收，得到持仓市值变化，再计算目标仓位。只输入当时可知且有来源的数据。以平台账户变动反推这些字段时，只能验证给定调整下的后续交易。

账本按买入成交金额加权计算每股成本，费用单独扣款。公司行动后成本按（旧每股成本减税前每股派息 `gross`）乘旧股数再除以新股数。旧文件缺失税前金额时，该仓位成本标为未知，摘要 `missing_costs` 统计无法核对的交易前和收盘成本观测数。

每日账本还记录交易前股数、退出受阻原因及因可用现金不足而跳过的减仓。交易前总股数、可卖股数按前日结算持仓核对，碰到隔夜变动需结合公司行动记录解释。受阻和跳过减仓的计数由本地计算，短窗导出缺少对应的逐笔诊断字段。

### 独立核验现金分红与送转

从项目根目录运行以下命令，将示例路径换成对应文件。每次使用新的输出目录。

```powershell
./.venv/Scripts/python.exe -m quant_backtest prepare-dividends trace.jsonl --net-ratio 0.80 --out runs/actions
./.venv/Scripts/python.exe -m quant_backtest replay-v0 trace.jsonl --strategy ../0-1/joinquant_smallcap_v0.py --minute-bars minutes.csv --dividends runs/actions/dividends.csv --factors factors.csv --audit-all --out runs/audit
```

首条命令按候选和决策报价涉及的证券查询 BaoStock 除权除息年度数据，保存原始事件和未复权除息日行情。可加 `--raw runs/actions/raw` 复用同一窗口的缓存。净额按税前每股金额乘显式参数计算，0.80 为本次聚宽样本模型假设。登记日与上个交易日不同、延迟支付、送转股上市日期与除权日不同或无法核实提前公告的事件会标记为 unsupported，遇到实际持仓时中止。暂缺不足一股的分配规则和补税证据。

在聚宽按天运行 `tools/joinquant/action_probe.py`，日期 2015-06-01 至 2015-07-17，起始资金 100000 元。登记日 09:35 尝试买入 100 股，除权日同一时间尝试清仓。用 ACTION 日志核对持股、可卖量、成交量、平均成本和交易前后现金。该历史实验只覆盖深圳市场的同日上市样本，订单能否成交还受停牌等条件影响。

聚宽日线后复权因子 CSV 含 `time,code,factor`，日期格式为 YYYY-MM-DD。仅在持有现金分红股的除息日，使用前收盘价乘以上一交易日和当日的因子之比，四舍五入到分，作为盘前估值。缺少任一因子即报错。账本保留原始除息参考价、因子与实际采用的估值。成交和收盘仍用未复权行情。未指定因子时采用供应商原始除息参考价。

默认遇到首个交易差异停止。加 `--audit-all` 后沿用本地账户继续重放，记录每日 differences 和全期字段计数，仍将不一致报告为失败。排名差异另见 rank_differences。缺少必需输入时立即报错。

### 复算买入并持有

在项目根目录使用已安装依赖的 Windows 虚拟环境。若按部署手册新下载快照，用 `data/sh-2024q1` 替换示例路径。固定的持有信号由同一回测引擎执行。

```powershell
@'
from datetime import date
from pathlib import Path
from quant_backtest.engine import Settings, backtest

settings = Settings("sh.600000", date(2024, 1, 2), date(2024, 3, 29), benchmark="sh.000001")
summary, _, _ = backtest(Path("data/baostock-sample"), settings, signal=lambda *_: True)
print(summary["final_equity"], summary["net_return"], summary["max_drawdown"])
'@ | ./.venv/Scripts/python.exe -
```
