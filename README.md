# Crypto Radar CLI

**多周期加密货币全市场扫描器｜单点入场｜固定风险点数｜规则化最优观察单**

这是一个只依赖 Python 标准库的命令行研究工具。它从 Binance USDⓈ-M 永续公开行情读取全部活跃的 `USDT` 永续合约，按 4H / 1H / 15M / 5M 做多周期结构分析，给四单参考策略打分，最后输出评分最高的一单。Binance 在某些云主机/GitHub Actions 地区返回 HTTP 451 时，会自动切换到 OKX 的加密货币 USDT 永续行情完成同一轮扫描。

> 仅用于行情研究、扫描排序与复盘训练，不构成交易建议，不保证收益，**不会也不能代替用户下单**。模型评分不是胜率，不是交易信号保证。

> **全网扫描推送（已恢复原格式）：** `.github/workflows/scan.yml` 仍由 [JiktianxCryptoRadarBot](https://t.me/JiktianxCryptoRadarBot) 每轮分开发送 **全市场最优单、ETHUSDT 专单、BTCUSDT 专单** 三条完整消息，保留原单点入场、止损止盈、EasiCoin保证金口径、触发/失效条件及 AiCoin 清算段。BTC/ETH 的入场、止损、止盈已按整数挂单价取整（做多支撑向下、做空压力向上），其他币保留各自交易所 tick 精度。`tianci_v3_market.py` 的四卡合并版只保留为手动预览，不再由自动任务调用；说明见 [TIANCI_V3.md](TIANCI_V3.md)。

## 1. 核心能力

- 自动发现全部 Binance USDT 永续合约（当前约 500+ 个，随交易所调整）
- **逐周期 K线根数：4H最多150根、1H最多200根、15M最多250根、5M最多300根**；全部只取**已收盘**K线，自动剔除未收盘K线，不引用未来数据
- 纯标准库：EMA、MACD、RSI、ATR、摆动高低点、支撑压力聚类、斐波那契、成交量/主动买卖代理、资金费率
- 四单观察方案：回踩确认多、深度回调多、反弹受阻空、高位诱多空
- **单点入场，不扩展区间**；逐币读取 **EasiCoin官方单仓最大杠杆**；保证金止损区间 **120%–200%**；盈亏比要求 **1:1.5以上**
- **仓位管理**：默认账户本金 **10,000 USDT**、单次开仓保证金 **100 USDT**；自动换算逐币名义仓位、数量、止损/止盈USDT与占账户比例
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
| `reports/latest.md` | 完整中文分析：天赐V2独立复核面板 + 雷达自定义评分/四单 + 全市场评分榜 |
| `reports/latest.json` | 扫描元数据、最优单完整数据、Top50摘要、Top10详情、`tianci_v2`复核数组 |
| `reports/tianci_v2.md` | **BTC/ETH的V2固定规则分、四阶段时序、四候选、固定SL/TP1/TP2与六角色复核** |
| `reports/tianci_v2.json` | V2复核的结构化证据、淘汰原因和数据质量 |
| `reports/best_order.json` | **本轮雷达自定义模型评分最高的观察单**（不是天赐V2执行单） |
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
| `--limit` | 不设 | 兼容旧版的统一覆盖：设N时四个周期都取N根；不设则使用下面的逐周期默认值 |
| `--limit-4h` | `150` | 4H最多取150根已收盘K线 |
| `--limit-1h` | `200` | 1H最多取200根已收盘K线 |
| `--limit-15m` | `250` | 15M最多取250根已收盘K线 |
| `--limit-5m` | `300` | 5M最多取300根已收盘K线 |
| `--workers` | `6` | 并发线程数；有全局限速滑动窗口，不建议超过10 |
| `--max-symbols` | 不限制 | 仅取成交额前 N 个（调试/快速试跑） |
| `--output-dir` | `reports` | 输出目录 |
| `--risk-mode` | `atr` | 标准点换算：`atr`、`percent`、`absolute`，见下文 |
| `--leverage` | 不设 | 默认逐币使用EasiCoin官网单仓最大杠杆；只有调试时才手动覆盖为统一杠杆 |
| `--min-loss-pct` | `120` | 保证金止损下限百分比（默认120，即120%）；价格下限 = 120 ÷ 该币EasiCoin最大杠杆 |
| `--max-loss-pct` | `200` | 保证金止损上限百分比（默认200，即200%）；价格上限 = 200 ÷ 该币EasiCoin最大杠杆 |
| `--account-equity-usdt` | `10000` | 账户本金/USDT（默认10,000） |
| `--margin-per-trade-usdt` | `100` | 单次开仓的保证金/USDT（默认100，不是名义仓位）；名义仓位=100×该币EasiCoin最大杠杆 |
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

- 每 5 分钟运行一次（GitHub 定时任务可能有延迟）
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
4. **资金面、技术结构证据与加权评分**：多周期、成交量、CVD、Funding、OI；历史针头、流动性清扫、ICT OB/FVG、道氏/K线、斐波那契七项加权100分
5. **四单策略参考**：单点入场、止损、止盈、价格幅度、该币EasiCoin杠杆对应保证金盈亏、盈亏比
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

### 6.3 EasiCoin逐币杠杆、120%–200%保证金止损与盈亏比≥1:1.5

所有“亏损/止盈百分比”统一按**保证金收益率**计算，不是价格涨跌幅，也不是账户总资金比例：

`保证金盈亏% = 价格变动% × 该币在EasiCoin的单仓最大杠杆倍数`

1. **逐币杠杆来源**：每次扫描调用EasiCoin官网公开的 `dynamic_symbol` 接口，取 `LinearPerpetual` 中 `contractStatus=Trading`、`quoteCurrency=USDT` 的币种，以 `spPosMaxLeverageE2 ÷ 100` 作为杠杆。若官网临时不可访问，才使用包内保存的官方快照，并在元数据中标明；可查看 `reports/all_plans.csv` 每行的 `leverage` 和 `leverage_source`。没有EasiCoin杠杆参数的OKX合约不参与本次排名，避免用错杠杆。
2. **保证金止损区间120%–200%**：对每个币自己的杠杆L，先算价格止损上下限：
   - 价格止损下限 = `120% ÷ L`
   - 价格止损上限 = `200% ÷ L`
   - 例如 BTCUSDT、ETHUSDT的EasiCoin最大杠杆为200倍，止损价格区间就是 **0.60%–1.00%**；INJUSDT为75倍，对应 **1.60%–2.67%**；50倍对应 **2.40%–4.00%**。
3. **结合结构波动基准**：默认先以该币5分钟ATR14作止损基准（`--risk-mode percent/absolute`为可选旧模式）。若ATR基准换算的保证金亏损低于120%，**放宽到120%下限**；高于200%，**压缩到200%上限**。因此每个方案都明确显示实际保证金止损（120%–200%之间）。
4. **盈亏比1:1.5以上**：止盈距离≥止损距离×1.5。取偶数个tick的止损距离2n、止盈距离3n，可得到精确的1.50；tick很粗时止盈向上取整，盈亏比只会更高不会更低。每单只有一个止盈目标，不再输出TP2。
5. 报告与Telegram同时写出：该币自己的入场、止损、止盈、价格幅度、EasiCoin杠杆下对应的保证金亏损/收益、盈亏比，以及是否触发下限放宽/上限压缩。`all_plans.csv`对全部已分析币种×四单逐条列出这些字段。

例：BTC在EasiCoin最大200倍。若ATR基准价格止损只有0.30%（保证金60%），低于下限，就按120%保证金下限放宽到价格0.60%；止盈距离=0.60%×1.5=0.90%，对应保证金盈利约180%。若ATR基准为价格1.50%（保证金300%），高于上限，就压缩到1.00%（保证金200%），止盈距离=1.00%×1.5=1.50%（保证金约300%）。因此不同币种的止损、止盈价格点位不同，但都在各自EasiCoin杠杆对应的保证金止损区间内，且盈亏比≥1:1.5。

**以上未计手续费、资金费率、滑点；高杠杆下交易所实际强平价可能早于理论止损价，尤其全仓、维持保证金变化或资金费率时。开仓前必须核对平台的逐仓/全仓模式、实际强平价与维持保证金。**

### 6.4 固定本金与单次保证金仓位管理

默认 `--account-equity-usdt 10000 --margin-per-trade-usdt 100`：

- **账户本金**：10,000 USDT。
- **单次开仓保证金**：100 USDT，占本金1.00%。
- **名义仓位USDT** = 单次保证金 × 该币EasiCoin最大杠杆。例：BTC/ETH为200倍→100×200=20,000 USDT名义仓位；INJ/JTO为75倍→7,500 USDT；RIVER为50倍→5,000 USDT。
- **持仓数量（币）** = 名义仓位USDT ÷ 单点入场价。例：BTC入场49,374时约0.4051 BTC；JTO入场0.1695时约44,247.79 JTO。实际下单还要按交易所的合约面值、最小下单量、步长取整，并复核保证金是否足够。
- **止损预计亏损USDT** = 单次保证金 × 保证金止损百分比。默认保证金止损120%–200%→每单约亏120–200 USDT，占10,000 USDT本金的1.20%–2.00%。
- **止盈预计盈利USDT** = 单次保证金 × 保证金收益率；盈亏比≥1:1.5，因此盈利至少是止损金额的1.5倍（当前规则实际约180–300 USDT）。
- **止损/止盈占本金比例** = 对应USDT ÷ 10,000 × 100%。

四单是**备选情景而非同时开仓**。若每单保证金都是100 USDT，四个备选全部挂单占用上限为400 USDT（本金的4%），但同一时间不应让相互冲突的多空方案重复成交。以上未计手续费、资金费率和滑点；200倍等高杠杆下实际强平价可能早于理论止损价。

### 6.5 交易者指定的七项100分评分模型

| 维度 | 权重 | 自动化证据 |
|---|---:|---|
| 历史转折点与针头位置 | 25% | 多周期摆动点聚类权重/触及次数 + 15M/5M相对该单点的长下影或长上影拒绝次数 |
| 流动性清扫与诱多诱空 | 20% | 近30根5M是否扫破该单点后收回 + 实际OI变化、Funding、CVD对齐；清算热力图缺失时不用假数据 |
| 4小时及1小时趋势结构 | 15% | 4H/1H的EMA、MACD、摆动结构合成bias，只奖励与候选方向一致的周期趋势 |
| ICT订单块与FVG缺口 | 15% | 近42根K线的三K未回补FVG + 反向K线后位移形成的订单块，按与候选单点距离和新鲜度评分 |
| 成交量与MACD动能 | 10% | 5M/1H方向性成交额、量比 + 15M MACD柱/斜率、RSI相对候选方向的确认 |
| 道氏理论及K线形态 | 10% | 15M摆动HH/HL或LH/LL结构 + 5M吞没、锤子/射击之星、2B近似 + **15M/5M的123反转** |
| 斐波那契辅助验证 | 5% | 最近主要摆动腿回撤位与候选单点距离 |

状态：`≥78` 强候选·待确认｜`64–77` 可跟踪·待确认｜`50–63` 观察·待确认｜`<50` 观望。

**内部研究闸门（v1.7.2）**：代码内部仍计算4H强度/EMA、入场距离、TP1前阻力、V2硬时序，用于研究和报告淘汰原因；但按用户明确要求，Telegram推送模板不再显示“硬否决/仅供复盘/否决原因”等后加警示，恢复原有完整扫描单样式（单点、止损、止盈、杠杆、仓位、预计盈亏、触发与失效），包括BTC/ETH专单。闸门结果保留在JSON和报告中供核对，推送文案不等于已经触发或实际下单。

**123反转（独立识别，已接入评分）**：15M、5M分别寻找相邻且时间有序的三个摆动点。看涨123：点1前EMA20<EMA50的下降趋势 → P1摆动低 → P2反弹高（幅度至少0.35×该周期ATR） → P3回踩低不跌破P1（允许至多0.06×ATR或0.08%的插针试探，并标记“P3略破P1属试探”） → 此后有已收盘K线突破P2确认；若确认后收盘跌回P3下方则标为失效。看跌123：点1前EMA20>EMA50的上升趋势 → P1摆动高 → P2回调低 → P3反抽高不超过P1 → 收盘跌破P2确认，收盘重新站上P3则失效。**触发位=P2，失效位=P3。** 每个周期/方向只保留最新一次尝试；距P3超过24根K线的旧形态只展示、不再参与增分。识别到同向且未过期的确认/形成中123会在“道氏理论及K线形态”里增分，反向且未过期的123会减分；报告的4.2节逐条列出P1/P2/P3价格、周期、状态、距P3根数和触发/失效位。

每个币生成四个条件方案，每个方案分别按上述七项评分，报告先展示最优方案的证据，再展示四单策略；排名先排除24h成交额低于`--min-volume`的合约，评分相同再比4H/1H趋势分、24h成交额。评分低且证据互相冲突时，状态为“观望”，不强行给方向。

> 所有技术指标与评分均为规则化近似。没有历史胜率校准、没有组合相关性检查、没有真实滑点/冲击成本建模；不能把模型评分当作收益预期。

### 6.6 天赐V2独立复核层（BTC/ETH，旁路，不覆盖雷达分）

用户既有“完整版1模式”框架与雷达的自定义设置不是同一套规则。为保留用户后续明确指定的逐币EasiCoin杠杆、保证金止损120%–200%、单次保证金100U/本金10000U、雷达七项自定义权重和1.5R观察计划，同时避免把这些数字误称为原版V2，本版新增`crypto_radar/v2.py`，对**BTC/ETH**独立重算：

- V2固定评分100分：大周期趋势25、多周期共振20、裸K结构15、量价资金面15、动能10、斐波那契10、流动性5；门槛**75**。
- 四阶段硬时序：`0等扫 → 1已扫/15M未收回 → 2已收回等独立5M首次复测 → 3首次合格复测`；只有阶段3可进入风险审核。候选位来自冻结的历史拐点，不造点位。
- V2固定点数：ETH SL12/TP1 20/TP2 25；BTC SL350/TP1 600/TP2 750；毛R至少1.6/2.0。硬否决含4H结构+EMA、1H反向延续、止损包不住扫单极值、偏离入场、TP1前结构阻挡、同向Funding>0.1%、评分不足等。
- OKX严格V2分不采用OI增量/CVD（缺失记0）；雷达自己的OI、CVD代理仍只进入雷达分，两者隔离。
- 行情窗口沿用用户最新定制`4H150/1H200/15M250/5M300`已收盘K线。原V2窗口为每周期120–200根，本次15M250、5M300高于原上限，是用户明确覆盖，所以输出称**适配版复核**，不宣称原基准完全复现。
- 该层是**闭合K线只读复核**，未使用未收盘K线；原`tianci.yml`仍负责实时未收盘守卫、通知与冷却。BTC+ETH全局最多一个V2闭合K线合格者；无合格者时固定输出**观望**。
- `latest.md`顶部显示V2面板；`tianci_v2.md`是完整详版。原天赐V2的时序缺陷（清扫极值只取最后一根、再次触位重置首复测）已在两套实现同步修复并由过滤测试覆盖。

## 7. 数据与真实性

### 6.7 裸K价格行为观察层（v1.8.0）

新增`crypto_radar/price_action.py`，逐周期读取**已收盘K线**的实体、上下影、收盘位置、吞没/内包/外包，以及确认波段后的H1/H2、L1/L2次级别回调近似、近20根突破/假突破状态、顺势K占比和跟随确认，写入JSON的`price_action`和报告研究章节。该层仅为背景证据：**不参与评分、不改变硬闸门、不进入Telegram**。尚未做历史回测，不能宣称提高胜率；Telegram保持原完整扫描单格式（单点/止损/止盈/杠杆/仓位/预计盈亏/触发失效/AiCoin）。

- 主数据源：`https://fapi.binance.com` 公共 USDⓈ-M 永续接口。`--exchange auto`（默认）在 Binance 返回 HTTP 451/网络错误时自动切换到 `https://www.okx.com/api/v5` 的加密货币 USDT 线性永续（`instCategory=1`，约288个；自动排除股票/商品类代币合约）。
- Binance接口：`/fapi/v1/exchangeInfo`、`/fapi/v1/time`、`/fapi/v1/ticker/24hr`、`/fapi/v1/premiumIndex`、`/fapi/v1/klines`、`/futures/data/openInterestHist`。OKX接口：`/public/instruments`、`/public/time`、`/market/tickers`、`/market/candles`、`/public/funding-rate`、`/rubik/stat/contracts/open-interest-history`、`/rubik/stat/taker-volume`。
- 仅保留 `close_time < now` 的K线；同一轮的4H/1H/15M/5M都截止到扫描时刻，不使用未来数据
- 每轮分析155个交集合约，每个合约4个周期=620个K线请求；4H/1H/15M/5M分别取150/200/250/300根已收盘K线。OKX单页最多300行且可能含未收盘，取300根已收盘时会自动向前翻页；Binance多请求1根冲销未收盘占用。客户端使用滑动窗口请求权重/速率保护并对429/网络错误重试；`latest.json.meta.closed_candle_counts`记录每周期实际请求和取得的最小/最大/平均根数用于核验。
- **真实接入**：OKX每合约的公开Funding、OI历史（最后12根5M，算名义持仓美元值及变化%）；CVD方向使用OKX rubik的taker buy/sell成交额，按基础币种全合约聚合、最后12根5M，是聚合代理而非单合约逐笔CVD。Binance可用时用每合约的官方OI历史与K线takerBuyQuote。 
- **AiCoin关键清算档**：扫描后对雷达原始候选前10及BTC/ETH读取AiCoin公开`/liquidation-heatmap/<coin>`页面由服务端渲染的清算档（现价上下8%内金额最大8档，带交易所、口径、估算金额与距离）。这是真实来源的关键清算档，不声称是完整时间×价格热力矩阵；有页面缺失/仅Hyperliquid覆盖时明确标注，不混加不同venue的金额。官方OpenAPI的map接口需要`futures:LIQUIDATION_MAP`权限，内置免费key实测403，因此本实现读取同站公开页面而不硬塞付费key。
- **缺失/近似**：没有完整订单簿深度及逐笔大单（公开REST没有账户级强平数据，AiCoin只做关键档补充）；订单块/FVG/123/2B为公开K线的规则化近似，不是人工标注；未计资金费率累计、手续费、滑点、盘口冲击和链上数据。
- Binance API在部分地区/网络返回HTTP451时，`auto`会用OKX回退；每个合约的衍生品数据获取失败不会中断扫描。雷达中缺失的资金对齐项记0分（不再用中性0.5送分）；OKX K线自带的占位50%主动买入量不会回退成真实资金分。失败合约写入`latest.json.meta.errors`，不进入排名。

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
