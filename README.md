# Crypto Radar CLI

**多周期加密货币全市场扫描器｜单点入场｜固定风险点数｜规则化最优观察单**

这是一个只依赖 Python 标准库的命令行研究工具。它从 Binance USDⓈ-M 永续公开行情读取全部活跃的 `USDT` 永续合约，按 4H / 1H / 15M / 5M 做多周期结构分析，给四单参考策略打分，最后输出评分最高的一单。Binance 在某些云主机/GitHub Actions 地区返回 HTTP 451 时，会自动切换到 OKX 的加密货币 USDT 永续行情完成同一轮扫描。

> 仅用于行情研究、扫描排序与复盘训练，不构成交易建议，不保证收益，**不会也不能代替用户下单**。模型评分不是胜率，不是交易信号保证。

## 1. 核心能力

- 自动发现全部 Binance USDT 永续合约（当前约 500+ 个，随交易所调整）
- 4H、1H、15M、5M 各取最多 100 根**已收盘** K线，自动剔除未收盘K线，不引用未来数据
- 纯标准库：EMA、MACD、RSI、ATR、摆动高低点、支撑压力聚类、斐波那契、成交量/主动买卖代理、资金费率
- 四单观察方案：回踩确认多、深度回调多、反弹受阻空、高位诱多空
- **单点入场，不扩展区间**；每个币种各自计算止损止盈；**200倍杠杆、单笔最大保证金亏损≤200%**（对应价格止损≤1.00%），盈亏比固定 **1:1.2**
- 7 个维度、100 分制规则评分；评分最高单自动进入“最终主策略”
- 自动生成中文 Markdown 报告、JSON 结构化结果、`best_order.json`
- `watch` 循环自动扫描；支持 Telegram 可选推送
- GitHub Actions 定时运行 / 手动触发 / 上传报告
- 不需要 API Key（公开市场数据）；没有任何交易端点或下单代码

## 2. 安装与启动

要求 Python ≥ 3.10；无需第三方依赖。

### 方式 A：从 GitHub 直接安装

```bash
git clone https://github.com/jiktianx/gggg.git
cd gggg
python -m pip install .
```

或者不 clone：

```bash
python -m pip install "git+https://github.com/jiktianx/gggg.git"
```

安装后直接启动：

```bash
crypto-radar scan
```

Windows PowerShell 如果使用 `pip install "git+https://..."`，请保留引号。

### 方式 B：不安装，直接从目录运行

```bash
cd crypto-radar
python -m crypto_radar scan
```

Windows 也可以直接运行仓库根目录的 `crypto-radar.cmd scan`（以及 `scripts\run.ps1 scan`）。

Windows 没有把 `python` 加入 PATH 时，把 `python` 换成你的 Python 解释器路径。

## 3. 一分钟使用

```bash
# 全市场扫描：默认评优池要求24h成交额≥500万USDT，但底层仍请求所有活跃USDT永续
crypto-radar scan

# 只看 ETH、BTC、SOL
crypto-radar scan --symbols ETHUSDT,BTCUSDT,SOLUSDT --min-volume 0

# 更严格流动性：只把24h成交额≥500万USDT的合约放进评优池
crypto-radar scan --min-volume 5000000

# 调试：只扫成交额前30个合约
crypto-radar scan --max-symbols 30

# 每15分钟重复扫描（Ctrl+C 停止）
crypto-radar watch --interval 15m
```

只测试 Telegram 连通性、不读取行情：

```bash
crypto-radar test-telegram
```

在 GitHub Actions 页面手动点击“Run workflow”时，也提供与旧“天赐”类似的 **“仅测试私聊，跳过行情”** 复选框；正常要报告时保持不勾选。

每次扫描后都会在 `reports/` 生成：

| 文件 | 内容 |
|---|---|
| `reports/latest.md` | 完整中文分析：八个章节 + 全市场评分榜 |
| `reports/latest.json` | 扫描元数据、最优单完整数据、Top50 摘要、Top10 详情 |
| `reports/best_order.json` | **本轮模型评分最高的单子**（最适合接入通知/其他脚本） |
| `reports/best_order.txt` | 可直接阅读/转发的纯文本最优单摘要 |
| `reports/all_plans.csv` | **全部已分析币种 × 四单**的入场、止损、止盈、止损幅度、盈亏比与风控压缩标记 |
| `reports/scan_YYYYMMDD_HHMMSS.md/json` | 同一轮结果的带时间戳副本 |

终端同时打印 Top10 和最优单摘要，不需要打开报告文件。

## 4. 命令参数

| 参数 | 默认 | 说明 |
|---|---:|---|
| `--symbols` | 全市场 | 逗号分隔合约，如 `BTCUSDT,ETHUSDT` |
| `--exchange` | `auto` | `auto`=优先Binance、遇地区限制/故障切OKX；也可选 `binance`、`okx` 强制单一行情源。GitHub Actions 云主机建议保持 `auto` |
| `--min-volume` | `5000000` | 评优池的24h USDT成交额下限；底层仍会请求全量后再筛选。设为 `0` 全量参与排名（低流动性币种滑点与插针风险更高） |
| `--limit` | `100` | 每个周期 K线根数；>100 会提高 Binance 请求权重 |
| `--workers` | `6` | 并发线程数；有全局限速滑动窗口，不建议超过10 |
| `--max-symbols` | 不限制 | 仅取成交额前 N 个（调试/快速试跑） |
| `--output-dir` | `reports` | 输出目录 |
| `--risk-mode` | `atr` | 标准点换算：`atr`、`percent`、`absolute`，见下文 |
| `--leverage` | `200` | 使用杠杆倍数，用于把保证金亏损上限换算为价格止损上限 |
| `--max-loss-pct` | `200` | **保证金口径**的单笔最大亏损百分比（默认200，即200%）；价格止损上限 = 该值 ÷ 杠杆（200倍下为1.00%） |
| `--notify` | `none` | `telegram` 时启用可选推送 |
| `--alert-min-score` | `60` | `watch` / 通知模式下达到该评分才推送 |
| `--notify-symbols` | 空 | 除全市场最优外，额外固定推送这些币各自的模型最优单，逗号分隔（如 `ETHUSDT,BTCUSDT`）；不受 `alert-min-score` 限制 |

`watch` 额外参数：`--interval 15m`（`30s`/`15m`/`1h`）、`--iterations 1`（只跑指定轮数，0 为持续）。

### 可选 Telegram 推送

只设置环境变量即可，不需要修改代码；没有配置时会跳过推送但照常生成报告。程序也兼容 `TG_BOT_TOKEN` / `TG_CHAT_ID` 这两个旧变量名。GitHub 工作流默认使用新的 `TELEGRAM_BOT_TOKEN` 作为独立机器人，避免与仓库原有的“天赐”监控共用同一个机器人；聊天ID可单独设 `TELEGRAM_CHAT_ID`，不设时回退到现有的 `TG_CHAT_ID`（同一个Telegram用户ID）。

`TELEGRAM_CHAT_ID` / `TG_CHAT_ID` 支持用英文逗号分隔多个本人私聊ID，适合主号和小号都接收同一份提醒。

```powershell
$env:TELEGRAM_BOT_TOKEN = "你的Bot Token"
$env:TELEGRAM_CHAT_ID   = "你的Chat ID"
crypto-radar watch --interval 15m --notify telegram --alert-min-score 60
```

Telegram Bot Token 只应放在本机环境变量或 GitHub Actions Secrets，不要写进仓库。

## 5. 自动运行

### 本机循环

```bash
crypto-radar watch --interval 15m --min-volume 5000000
```

### GitHub Actions

仓库已包含 `.github/workflows/scan.yml`：

- 每 15 分钟运行一次（GitHub 定时任务可能有延迟）
- 支持 Actions 页面手动 `Run workflow`
- 安装本仓库并执行全市场扫描
- 把 `reports/` 作为 artifact 上传，保留14天
- 在仓库 Settings → Secrets → Actions 设置 `TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID` 后，每轮固定推送三条：**全市场最优单 + ETHUSDT 专单 + BTCUSDT 专单**；三个币种各自的评分、单点入场、止损止盈、触发与失效条件都会分别说明

> 把本地目录上传到 GitHub 后，工作流才能运行。公开仓库的 Actions 运行记录和 artifact 对他人可能可见；不要提交任何私密数据。

## 6. 分析框架

### 6.1 八个报告章节

1. **当前行情综合研判**：4H/1H/15M/5M 趋势、主要方向、当前操作、优先观察点
2. **多周期结构分析**：每周期裸K/均线结构 + 八步周期递进确认
3. **关键支撑压力与斐波那契**：摆动点聚类 + 最近5分钟主要摆动腿回撤
4. **量价关系与交易模型评分**：成交量、主动买卖代理、资金费率、OB近似区 + 100分评分
5. **四单策略参考**：单点入场、止损、止盈、价格幅度、200倍保证金盈亏、盈亏比
6. **行情走势推演图**：Mermaid 条件情景，不使用未来K线
7. **TradingAgents 风格多角色决策**：TA / Bull / Bear / Trader / Risk / PM 的本地规则化摘要
8. **最终主策略**：评分最高的观察单 + 入场条件 + 失效条件 + 当前操作

附加：全市场评分 Top10（Markdown）/ Top50（JSON）。

### 6.2 四单与单点

每轮对每个合约生成四个**条件观察方案**，按以下顺序写入报告：

| 单 | 名称 | 方向 | 入场参考 |
|---|---|---|---|
| 第一单 | 回踩确认多 | 做多 | 最近支撑聚类 |
| 第二单 | 深度回调多 | 做多 | 下一层支撑聚类 |
| 第三单 | 反弹受阻空 | 做空 | 最近压力聚类 |
| 第四单 | 高位诱多空 | 做空 | 下一层高位压力聚类 |

每个方案必须满足自己的触发条件才允许开单；未触及单点、未确认、方向已越过入场位的方案输出“观望/错过，不追单”。**不设置“入场区间”，不扩展区间试仓。**

### 6.3 200倍杠杆、保证金亏损上限与1:1.2

这里所有“最大亏损”均按**保证金收益率**计算，不是价格跌幅，也不是账户总资金亏损比例：

`保证金盈亏% = 价格变动% × 杠杆倍数`

默认 `--leverage 200 --max-loss-pct 200`，所以：

**允许的价格止损上限 = 200% ÷ 200 = 1.00%**。这个换算后的价格上限会强制作用到**每一个币种的每一个方案**。

每个币种、每个方案都用自己的**单点入场价、最小报价单位和波动率**单独计算：

1. 基准止损距离：`--risk-mode atr`（默认）取5分钟ATR14；`percent` 取入场价×0.53%；`absolute` 取12个报价单位。
2. **强制保证金亏损上限**：把基准止损距离与 `入场价 × (max-loss-pct ÷ leverage)`（默认1.00%）比较，超过就压缩到该上限以内，然后才计算止盈。
3. **统一盈亏比1:1.2**：止损距离取5个tick的整数倍n，止盈距离取6n个tick，`6n ÷ 5n = 1.20`，按各自交易所tick取整后仍保持1:1.2。极少数tick很粗不足5个tick的个例至少保留1个tick并向上取整止盈，盈亏比只高不低。每单只有一个止盈目标，不再输出TP2。
4. 报告和Telegram同时写出：该币自己的入场、止损、止盈、价格变动幅度、200倍下对应的保证金亏损/收益、盈亏比，以及该单是否触发了保证金风控压缩。`all_plans.csv`对全部已分析币种给出同样四套计划。

例：入场价100，ATR基准止损3（价格-3%），200倍下保证金亏损将是600%，超过200%上限，所以自动压缩到价格止损1.00（-1.00%，保证金-200%）；止盈距离=1.00×1.2=1.20（价格+1.20%，保证金约+240%）。若另一低波动币基准止损仅-0.30%，未触发上限，则保留-0.30%（保证金-60%），止盈价距0.36%（保证金+72%），盈亏比1:1.2。**规则对所有币种一致，但每个币自己算出的价格点位不同。**

`6.4`之前的“未乘杠杆”仅指旧版价格收益率。现在两条都给出：价格收益率 = `止盈距离 ÷ 单点入场价 × 100%`；保证金预计收益率 = 价格收益率 × 200。**未计手续费、资金费率、滑点；在200倍杠杆下交易所实际强平价可能早于理论止损价，尤其全仓、维持保证金变化或资金费率时。开仓前必须核对平台实际爆仓价。**

### 6.4 100分评分模型

| 维度 | 满分 | 自动化口径 |
|---|---:|---|
| 大周期趋势 | 25 | 4H EMA位置、均线排列/斜率、MACD、摆动结构；候选方向与4H趋势一致得高分 |
| 多周期共振 | 20 | 1H/15M/5M 的带权方向一致性 |
| 裸K结构 | 15 | 候选压力/支撑的摆动点聚类权重 + 最近5M方向性动能 |
| 量价资金面 | 15 | 1H 方向性成交额代理 + taker 主动买入不平衡 + 资金费率反向拥挤度；**不含真实逐笔CVD、清算热力图** |
| 动能判断 | 10 | 顺势：RSI与MACD方向；逆势：超买/超卖 + 柱体转向 |
| 斐波那契 | 10 | 5M 主要摆动腿的 0.382–0.786 回撤与单点入场价的接近程度 |
| 流动性位置 | 5 | 单点是否位于多周期摆动高低点的汇合带 |

状态：`≥78` 强候选·待确认｜`64–77` 可跟踪·待确认｜`50–63` 观察·待确认｜`<50` 观望。

最优单选择：先排除 24h成交额低于 `--min-volume` 的合约；剩余评优池按“总分 → 大周期趋势分 → 24h成交额”排序；若没有任何合约达评优池，则回退到全部已分析合约。

> 所有技术指标与评分均为规则化近似。没有历史胜率校准、没有组合相关性检查、没有真实滑点/冲击成本建模；不能把模型评分当作收益预期。

## 7. 数据与真实性

- 主数据源：`https://fapi.binance.com` 公共 USDⓈ-M 永续接口。`--exchange auto`（默认）在 Binance 返回 HTTP 451/网络错误时自动切换到 `https://www.okx.com/api/v5` 的加密货币 USDT 线性永续（`instCategory=1`，约288个；自动排除股票/商品类代币合约）。
- Binance 接口：`/fapi/v1/exchangeInfo`、`/fapi/v1/time`、`/fapi/v1/ticker/24hr`、`/fapi/v1/premiumIndex`、`/fapi/v1/klines`。OKX 接口：`/public/instruments`、`/public/time`、`/market/tickers`、`/market/candles`。
- 仅保留 `close_time < now` 的K线；同一轮的4H/1H/15M/5M都截止到扫描时刻，不使用未来数据
- 每轮约 517×4≈2068 个K线请求（OKX约288×4≈1152个）；客户端使用滑动窗口请求权重/速率保护并对429/网络错误重试
- 不支持做空成本、资金费率累计、盘口深度、链上数据、真实清算数据；公开K线没有逐笔主动买卖标记，CVD/主动买入为 taker-buy 代理
- Binance API 在部分地区/网络会返回 HTTP 451；`auto` 会改用 OKX。OKX K线不提供 taker-buy、且批量拉取资金费率会增加很多请求，因此 OKX 回退轮这两项按中性0计，报告会明确标注；失败合约会写入 `latest.json.meta.errors`，不进入排名

## 8. 测试

```bash
python -m unittest discover -s tests -v
```

测试全部离线，不访问网络；覆盖指标、ATR/点数换算、四单方向与盈亏比、评分总和、JSON 可序列化。

## 9. 目录结构

```text
crypto-radar/
├─ crypto_radar/
│  ├─ analysis.py    # 指标、结构、支撑压力、四单、评分
│  ├─ exchange.py    # Binance/OKX公共数据客户端、限速与自动回退
│  ├─ scanner.py     # 全市场扫描、结果落盘
│  ├─ report.py      # 八段式中文报告、最优单摘要
│  ├─ notify.py      # 可选 Telegram
│  └─ cli.py         # scan / watch 命令行
├─ tests/
├─ reports/          # 首次扫描后生成
├─ scripts/run.ps1   # Windows 从源码目录直接启动
├─ .github/workflows/scan.yml
├─ pyproject.toml
└─ README.md
```

## 10. 合规声明

本项目只读取公开市场数据，不提供投资建议，不构成招揽，不执行交易，也不保证任何收益。使用者应自行承担使用与决策风险，遵守当地法律及交易所服务条款。
