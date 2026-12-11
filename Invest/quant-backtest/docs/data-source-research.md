# A 股数据源与可行性调研

[项目入口](../README.md) · [数据契约](data-contract.md) · [里程碑](roadmap.md)

## 调研范围

资料核对日期为 2026 年 12 月 11 日。首期按个人本地研究、沪深 A 股普通股估算。北交所、ETF、指数、两融和盘口数据需要独立核对权限、历史深度及交易规则。下文的起始日期来自公开资料，尚未用订阅账号实测全市场覆盖。

## 结论与选型

**本地落地可行。建议先用 2010 年起的日线跑通回测，再根据策略决定购买多少分钟数据。** 日频选股、周/月调仓可以用日线研究。日频信号加盘中执行，可以先补候选股票池的分钟数据。开盘后实时扫描全市场、用分钟截面排名的策略，才需要按交易日回填全市场分钟数据。

- **零预算启动**可用 BaoStock 获取沪深日线、交易日历、证券信息和复权因子，用 AKShare 或有权限的 Tushare 日线抽查。需要立即查看长样本时，也可评估社区的 `FREE_DATA_v0` 快照，独立核对其历史股票池、复权及授权。 [BaoStock API](https://baostock.com/api/) · [AKShare 股票文档](https://akshare.akfamily.xyz/data/stock/stock.html) · [社区快照](https://github.com/noblechang/a-share-data)
- **个人付费首选试样 Tushare Pro。** `stk_mins` 对 2010 年起的十年以上需求有明确接口文档，官网列价为 **2,000 元/年**，分钟权限单独购买。若希望覆盖 2005–2009 年，或全市场首次回填的交付效率更重要，同时试样 **BigQuant 和米筐 RQData**，对比早期小盘、退市股、批量导出及续期条款。 [Tushare 历史分钟](https://tushare.pro/document/2?doc_id=370) · [官方价目](https://tushare.pro/document/2?doc_id=290) · [BigQuant 分钟数据](https://bigquant.com/data/datasources/cn_stock_bar1m_c) · [米筐数据范围](https://www.ricequant.com/doc/quant/research.html)
- **策略频率决定数据门槛。** 1 分钟 OHLCV 足够做盘中择时和粗粒度成交仿真。开盘竞价、封板排队、逐笔盘口信号需要相应的竞价、逐笔或盘口数据，尤其是策略收益依赖成交先后顺序时。 [上证所行情历史数据说明](https://www.sseinfo.com/services/assortment/historical/)

## 数据来源对比

“可免费查询”“客户端开源”和“历史数据允许再分发”需要分别确认。下列价格是核对日的公开标价，适用范围以实际合同或套餐为准。

| 来源 | A 股日线 | A 股分钟线 | 费用、交付和需要确认的事项 |
| --- | --- | --- | --- |
| **BaoStock** | 免费 API。公开下载方案记录日线最早自 1990-12-19，个股按上市期和实际覆盖。适合先验证 2010 年起的沪深日线 | 提供 5/15/30/60 分钟。公开下载方案记载约近 5 年，未独立验证起点。接口无 1 分钟 | 适合日线主源候选及 5 分钟原型。停牌日可能生成零成交占位条，入库时保留交易状态。 [官方 API](https://baostock.com/api/) · [字段说明](https://github.com/zxygithub/baostock/blob/master/docs/pythonAPI.md) · [公开下载方案](https://github.com/zxygithub/baostock/blob/master/docs/data_download_plan.md) |
| **AKShare** | 开源 Python 客户端，覆盖多个上游。可用于日线抽查 | 东方财富等常用分时接口以近期数据为主。未核实可稳定回填十年以上的接口 | 适合样本核验和近期对账。批量历史覆盖及使用权限取决于上游。 [AKShare 股票文档](https://akshare.akfamily.xyz/data/stock/stock.html) · [项目源码](https://github.com/akfamily/akshare) |
| **社区公开快照 `FREE_DATA_v0`** | 项目公开列出 2010-01-04 至 2026-09-24 的沪深日线，称含退市股，另有复权因子和交易日历 | 快照不含分钟线 | GitHub Release 可下载，项目声明供学习研究。停牌、ST、涨跌停等状态涉及项目自身口径。适合快速原型或独立校验。 [项目及下载说明](https://github.com/noblechang/a-share-data) |
| **Tushare Pro** | `daily` 提供未复权历史日线，停牌日无条。低积分可试用，完整回填及其他表按实际积分权限 | `stk_mins` 文档写明自 **2010-01-01**，支持 1/5/15/30/60 分钟。权益价目表写 **2009 年**，采购规划按 2010 年，2009 年逐标的试查 | 个人标价 **2,000 元/年**。接口上限为 8,000 行/次、500 次/分钟、滚动 24 小时 30 万次。分钟使用指南限定学习和策略研究用途。确认早期及退市覆盖、商业授权和到期后留存。 [日线](https://tushare.pro/document/2?doc_id=27) · [分钟](https://tushare.pro/document/2?doc_id=370) · [价目](https://tushare.pro/document/2?doc_id=290) · [使用说明](https://tushare.pro/document/1?doc_id=234) |
| **BigQuant** | 未复权日表 `cn_stock_real_bar1d` 自 **2005-01-04**，含涨跌停价及累计后复权因子 | 未复权 `cn_stock_bar1m_c` 自 **2005-01-04**，按日期查截面。`cn_stock_bar1m` 按股票查长区间 | 个人页面显示 Pro **299 元/月**、Max M1 **599 元/月**。免费 SDK 开放授权日行情，Pro 本地下载有历史等限制，Max M1 面向更大规模本地研究。先确认哪个套餐有全历史分钟下载权、适用限额及是否提供文件交付。 [分钟表](https://bigquant.com/data/datasources/cn_stock_bar1m_c) · [日表](https://bigquant.com/data/datasources/cn_stock_real_bar1d) · [套餐](https://v6.bigquant.com/pricing) |
| **米筐 RQData** | 官方产品简介列 A 股日行情自 **2000 年** | 官方文档列 A 股、ETF 分钟线自 **2005 年**。SDK 可取 `1m` 和未复权价 | 提供独立 Python SDK。公开购买入口未查到可确认的当前个人报价和全量下载条款，询问配额、历史补包、退市股、覆盖北交所的套餐及到期后留存。 [官方产品简介](https://assets.ricequant.com/welcome/%E7%B1%B3%E7%AD%90RQData%E9%87%91%E8%9E%8D%E6%95%B0%E6%8D%AE%E8%A7%A3%E5%86%B3%E6%96%B9%E6%A1%88%E7%AE%80%E4%BB%8B.a528f1bd.pdf#page=1) · [历史范围](https://www.ricequant.com/doc/quant/research.html) · [SDK](https://www.ricequant.com/doc/rqdata/cli/manual) · [购买入口](https://www.ricequant.com/welcome/store/) |
| **聚宽 JQData** | 支持历史日线、本地 SDK | 支持 1 分钟和多分钟合成。当前套餐的最早可查年份未核实 | 可作候补，拿早期和退市样本验证。SDK 的停牌填充参数会影响价格和成交解释。 [官方 SDK](https://github.com/JoinQuant/jqdatasdk) · [价格接口口径](https://file.joinquant.com/fbb99d6567960652544526fb5e60c8c7/%E8%81%9A%E5%AE%BD%E6%8E%A5%E5%8F%A3%20get_price%20%E5%92%8C%20get_bars%20%E5%A4%84%E7%90%86%E8%A7%84%E5%88%99.pdf#page=2) |
| **上证所信息网络** | 沪市官方历史日 K | 沪市官方分钟 K，另有竞价、快照和逐笔产品。具体起点按品种询价确认 | “上证智能-历史数据”价单列单购日 K **1 万元/年**、分钟 K **2 万元/年**。适合沪市口径核验或明确需要交易所授权的采购，深市需另配。 [产品说明](https://www.sseinfo.com/services/assortment/historical/) · [官方价单](https://www.sseinfo.com/services/cpfwjg/) |

已经有机构或高校授权时，可以顺手询问 Wind、Choice、iFinD、CSMAR 或 RESSET。前几家有数据接口，后两家有研究用高频产品或馆藏。整机终端、机构 API、高校下载账号的权限可能不同，重点确认同一个账号能够覆盖的起始年份、可导出的字段、额度和离线使用范围。 [Wind 数据服务](https://www.wind.com.cn/portal/zh/WDS/index.html) · [Choice 手册](https://choice.eastmoney.com/choicewebfile/UserGuide.pdf#page=2) · [iFinD 接口](https://ftwc.51ifind.com/gwstatic/static/ds_web/quantapi-web/) · [CSMAR 高校馆藏示例](https://econpub.xmu.edu.cn/elib/db_detail/5/) · [RESSET 分时说明](https://libproxy.ruc.edu.cn/cwManager/profile/upload/2026/01/08/02859bed-74c4-412b-8839-52e796d3a984.pdf#page=6)

## 购买前如何验收

1. **要求一批真实样本。** 取 20–30 只沪深股票，覆盖主板和已上市时期的创业板、科创板，包含小盘、退市、改代码、除权、停复牌、ST、新股及一字涨跌停。每个年份抽若干交易日，重点看 2010–2012 年、2015–2016 年和最近一年。若考虑 2005 年方案，再抽 2005–2009 年。以当日应交易的股票为分母，按年份、交易所和样本类别报告覆盖，避免近年大盘股掩盖早期缺失。
2. **核对分钟和日线。** 先统一时区、标签含义、价格及成交量额单位，再把分钟汇总到同口径日线。逐项标记开收盘竞价、午间边界、停牌占位、无成交分钟和盘后固定价格交易。BigQuant 官方示例将开盘竞价标为 `09:25`，Tushare 官方示例首条为 `09:30`。检查原始时间和实际可用时间，按数据源定义合理的分钟网格与误差规则。验收要求主键零重复、价格关系合法，缺口和无法解释的对账差异逐项列出。 [BigQuant 时间戳说明](https://bigquant.com/data/datasources/cn_stock_bar1m_c) · [Tushare 样例](https://tushare.pro/document/2?doc_id=370)
3. **用书面条款确认本地交付。** 要一份按交易所、年份、板块和证券类型列出的覆盖清单，确认退市股、历史代码、增量与勘误、批量文件或 API 限额、是否允许本地长期缓存和到期留存。还要确认日线、指数/ETF、复权、涨跌停、财务数据分别需要哪些权限。若只能 API 下载，用样本测实速和压缩后大小，再决定整库回填。

## 本地框架建议

### 数据层和规模

- 采用 **Python + Parquet + DuckDB**。保留供应商原始批次，标准层统一代码、时区、价格与单位，研究层按需生成特征和复权视图。分钟数据先按市场和年月分区，避免每只股票每天一个小文件。保留批次来源、校验和、版本及请求游标，支持断点续传、幂等重跑和历史修订。回测固定数据版本、代码版本及参数，成交明细可追溯。 [DuckDB Parquet 性能指南](https://duckdb.org/docs/stable/guides/performance/file_formats)
- 十年沪深若按平均 4,000 只、245 个交易日/年、240 根/日估算，约 **980 万条日线、23.5 亿条 1 分钟线**。按压缩后每行 16–40 字节试算，单份分钟标准层约 **38–94 GB**，原始归档、修订版本和临时文件另计。以 Tushare 单次 8,000 行算，分钟回填理想下限约 **29.4 万请求**，实际还有切片、补缺和重试。先测一个月全市场分区的体积、下载速度和代表性查询，再决定是否全量下载或只保留动态股票池。
- 首期数据契约至少包含证券主表及代码沿革、交易日历、日/分钟未复权 OHLCV、分红送转与复权因子、每日停复牌/ST/涨跌停、历史指数成分和基准行情。证券用内部稳定标识连接历史代码，状态数据保留生效日和可用日。财务选股再引入带披露时刻和历史版本的数据。

### 如何避免未来函数

- **让读取接口接收决策时刻。** 行情记录保留 `bar_end` 和 `available_at`，财务、指数及公司行动保留生效日、公告或可用时间和版本。策略只拿得到 `available_at <= 决策时刻` 的记录。同日晚间披露的数据不能参与当日盘中信号。若只有披露日，保守地从下一交易日开盘可用，并记录该假设。财报更正从更正披露后才生效。 [米筐 PIT 财务接口说明](https://rqopen.ricequant.com/doc/quant/strategy-api.html)
- **动态重建历史股票池。** 按当时的上市和退市状态、历史成分、可用的风险状态及流动性过滤。持仓遇到停牌、退市整理或终止上市时，按可验证事件和预设处理规则入账。立项时就纳入退市股，避免直接用今天的全市场名单倒推历史。
- **明确信号和订单的先后。** T 日收盘价生成的日频信号，基线最早在 T+1 的允许时段尝试成交。使用整根分钟 K 线的信号，从随后第一个可用且允许交易的时段尝试成交。分钟边界若存在供应商延迟、尾部快照或竞价，先按可用时间推迟。用当时未复权价做交易与记账，特征按决策时点已知的信息取复权序列，并按实际公司行动更新仓位和现金。 [分钟时间戳例子](https://bigquant.com/data/datasources/cn_stock_bar1m_c) · [BaoStock 复权说明](https://www.baostock.com/mainContent?file=localdatafactorInfo.md)
- **让未来数据变化成为自动回归检查。** 截断或篡改某日之后的数据，之前的信号、订单和已完成成交应保持一致。另用合成样本覆盖晚间公告、财报更正、除权、停牌、跌停无法卖出、涨停无法买入、T+1 和历史成分切换。参数选择使用按日期滚动的样本外检验，并隔离最终检验区间。

### 撮合与第一版范围

- **信号批量计算，订单按事件顺序处理。** 用 DuckDB 和 Python 生成日/分钟信号，以一个小型事件循环处理订单、现金、可卖数量、公司行动、成交记录和估值。先支持普通股多头。日频基线可用下一交易日开盘价做近似，再加保守滑点及可交易检查。对成交量约束，开盘撮合只能使用开盘前可得的容量假设，或在选择按下一根 K 线区间成交时逐段确认，避免拿开盘后的全日成交量去决定开盘成交。
- **按交易日和板块应用规则。** 将 T+1、交易时段、涨跌停、申报单位、停牌、费用和税率按历史生效日期配置。无盘口时对一字板和竞价成交采用保守假设，输出拒单、撤单或零成交的原因。举例，上交所收盘机制在 2018-08-20 调整，证券交易印花税自 2023-08-28 减半。策略若依赖限价单的盘中触达顺序或排队，升级数据粒度或做成交假设的敏感性分析。 [上交所交易规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml) · [深交所交易规则](https://www.szse.cn/lawrules/rule/trade/current/t20260424_620190.html) · [上交所 2018 年调整](https://www.sse.com.cn/aboutus/mediacenter/hotandd/c/c_20180806_4607055.shtml) · [印花税调整](https://jiangsu.chinatax.gov.cn/art/2023/8/28/art_8349_432258.html)
- **实施顺序**是日线数据和可重跑的基线 → 一批日线与分钟样本对账 → 按策略实际需求扩展分钟回填。首版报告至少输出基准对比、净收益、回撤、换手、交易成本与未成交比例，配订单流水。用固定小样本手算核对现金和持仓，再跑长样本。
