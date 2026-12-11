# 部署与运行手册

[项目入口](../README.md) · [数据契约](data-contract.md) · [回测方法与验收](backtest-validation.md)

## 本机环境安装

默认使用 Python 3.11 虚拟环境。DuckDB 嵌入 Python 进程，程序直接读写项目目录下的 `data/` 和 `runs/`。安装依赖需要访问 Python 包仓库，BaoStock 下载命令需要访问其数据服务。使用生成的数据或已有快照可以离线回测。

首次使用时，从项目根目录在 PowerShell 执行以下命令。已有项目虚拟环境时，可以直接运行回测命令。

```powershell
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements.txt
./.venv/Scripts/python.exe -m quant_backtest --help
```

在 Linux 或 macOS 的终端，创建虚拟环境时可用 `python3.11 -m venv .venv`，后续示例用 `./.venv/bin/python` 调用该环境的解释器。

## 离线验证

从项目根目录在 PowerShell 执行以下命令。示例使用合成交易日历和行情，主要检查部署环境、数据读写和执行链路。

```powershell
./.venv/Scripts/python.exe -m quant_backtest demo --data data/demo
./.venv/Scripts/python.exe -m quant_backtest run --data data/demo --out runs/demo --symbol demo.stock --start 2024-01-02 --end 2024-03-01 --fast 3 --slow 8
./.venv/Scripts/python.exe -m unittest discover -s tests -v
```

## 使用真实日线

下列命令只下载一只股票和一个指数。指数代码通过 `--index` 获取，运行时通过 `--benchmark` 指定。真实样本采用常规主板涨跌停价估算，该假设由数据快照清单记录。

```powershell
./.venv/Scripts/python.exe -m quant_backtest fetch-baostock --data data/sh-2024q1 --symbol sh.600000 --index sh.000001 --start 2024-01-02 --end 2024-03-29 --approximate-main-board-limits
./.venv/Scripts/python.exe -m quant_backtest run --data data/sh-2024q1 --out runs/sh-2024q1 --symbol sh.600000 --benchmark sh.000001 --start 2024-01-02 --end 2024-03-29
```

`--start` 和 `--end` 必须落在快照日历的起止范围内。两者之间仅遍历日历标记的交易日。若要为指标加入预热数据，数据下载的起始日期应早于正式评价起点。回测可以调用正式起点以前已可见的历史行来计算指标。

已有 CSV 可放在 `data/` 下，按[数据契约](data-contract.md)组织字段并导入。

```powershell
./.venv/Scripts/python.exe -m quant_backtest ingest-csv --data data/custom-v1 --bars data/daily.csv --calendar data/calendar.csv
```

`--data` 在下载、合成和导入命令中指定新快照目录，在 `run` 中指定已有快照。`--out` 指向新结果目录。重复运行可沿用快照，并指定新的结果目录。

## 检查输出

| 路径 | 检查内容 |
| --- | --- |
| `data/<快照>/manifest.json` | 来源、区间、日历和行情行数、文件校验值 |
| `runs/<实验>/summary.json` | 回测参数、所用快照、收益、回撤、费用、未成交比例 |
| `runs/<实验>/orders.csv` | 信号日期、撮合日期、请求和成交股数、成交价、费用及订单状态 |
| `runs/<实验>/equity.csv` | 逐日现金、持仓、收盘估值、账户净值、基准水平 |

## 故障定位

| 现象 | 核对项 |
| --- | --- |
| 项目 Python 无法启动或缺少依赖 | 检查 `.venv` 下的解释器路径，通过该解释器安装 `requirements.txt` |
| 报输出路径已存在 | 选用新的快照或运行目录。保留旧快照有助于复现实验。 |
| 订单状态为 `missing_price_limits` | 补充当日实际涨跌停价，或在适用范围内显式启用 BaoStock 主板估算 |
| 持仓日出现缺失记录、昨收参照变化或收盘价不可用 | 核对相应日期的公司行动、数据缺口和发布时间。补齐可验证数据后，用新快照重跑。 |

## 可选的 Docker 部署

需要容器化运行时，可用 Docker Compose。`backtest` 是批处理服务名，同一个镜像可运行数据导入、行情下载和回测命令。

| 项目目录 | 容器内路径 | 内容 |
| --- | --- | --- |
| `data/` | `/app/data` | 交易日历、行情快照、待导入 CSV |
| `runs/` | `/app/runs` | 运行摘要、逐日净值和订单流水 |

目录以绑定挂载方式读写。`--rm` 移除的是任务容器，文件继续保存在主机目录。构建需要访问镜像和 Python 包仓库。示例运行的是已有的 `data/sh-2024q1` 快照，对应上文的下载命令。

```powershell
docker compose config --quiet
docker compose build
docker compose run --rm backtest run --data data/sh-2024q1 --out runs/sh-2024q1-docker --symbol sh.600000 --benchmark sh.000001 --start 2024-01-02 --end 2024-03-29
docker compose run --rm --entrypoint python backtest -m unittest discover -s tests -v
```

其他回测子命令可把上文的 `./.venv/Scripts/python.exe -m quant_backtest` 替换为 `docker compose run --rm backtest`。如果无法连接 Docker 引擎，用 `docker version` 检查 Linux 服务端状态。如果基础镜像拉取超时，可用 `PYTHON_BASE_IMAGE` 指定可访问的 Python 镜像，当前默认使用 Amazon ECR Public 上的 Docker 官方镜像。 [Dockerfile](../Dockerfile) · [Compose 配置](../compose.yaml) · [官方镜像目录](https://gallery.ecr.aws/docker/library/python)
