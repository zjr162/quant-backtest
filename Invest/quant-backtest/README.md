# A 股本地量化回测框架

当前版本 `0.1.0` 用于复现单标的日线策略，覆盖数据入库、按决策时点读取行情、下一交易日开盘撮合，以及订单和账户净值输出。项目默认在本机 Python 虚拟环境运行，Docker Compose 可用于容器化部署。日线与后续阶段的实现范围见[设计目标](docs/design.md)。

## 文档导航

| 文档 | 适合查阅的内容 |
| --- | --- |
| [设计目标与技术选型](docs/design.md) | 系统目标、首版范围、Python、Parquet、DuckDB 与 Docker 的选择依据 |
| [系统架构](docs/architecture.md) | 组件职责、数据流、交易日事件顺序和扩展接口 |
| [数据契约与版本管理](docs/data-contract.md) | CSV 与 Parquet 字段、时间语义、主键、校验和数据版本 |
| [部署与运行手册](docs/deployment.md) | 镜像构建、运行命令、目录挂载、数据导入和故障定位 |
| [回测方法与验收](docs/backtest-validation.md) | 策略定义、买入持有及指数基准、收益与回撤口径、真实样本复算 |
| [里程碑与验收顺序](docs/roadmap.md) | 已交付能力、后续阶段的依赖、交付物和验收标准 |
| [A 股数据源与可行性调研](docs/data-source-research.md) | 免费和商业数据、覆盖范围、采购前验收与历史容量估算 |

## 项目结构

| 位置 | 内容 |
| --- | --- |
| [`quant_backtest/`](quant_backtest/) | 数据适配、时点查询、策略、撮合与命令行入口 |
| [`tests/`](tests/) | 时序、成交、费用和异常输入相关测试 |
| [`compose.yaml`](compose.yaml)、[`Dockerfile`](Dockerfile) | 可选的容器构建和运行配置 |
| `data/`、`runs/` | 主机上的数据快照及实验输出，由运行命令产生 |

首次使用从[本机环境安装](docs/deployment.md#本机环境安装)开始。需要复核策略结果时，按[回测方法与验收](docs/backtest-validation.md)使用同一数据快照、交易规则和评价区间。
