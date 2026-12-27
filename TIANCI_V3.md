# 天赐 V3 · 全市场四单策略卡

**自动入口：** `.github/workflows/scan.yml`（全市场四单）；`.github/workflows/tianci-v3.yml`（V2严格诊断，BTC/ETH，自动恢复）
**全市场扫描：** `crypto-radar scan` 分析全部活跃 USDT 永续，再由 [tianci_v3_market.py](tianci_v3_market.py) 推送 **4 张简化策略单**。
**只读：** 不连接账户、不下单。

## 1. 每轮固定四单

1. **ETH**（固定）
2. **BTC**（固定）
3. **非ETH/BTC 评分第1**（全市场）
4. **非ETH/BTC 评分第2**（全市场）

V3评分是雷达观察评分（0–100），不是胜率。每轮顶部列出4个品种的评分，并用 `★当前最高观察` 标出4单里分数最高的一只。没有按4H过滤替换；原来的全市场扫描、评分与硬门槛逻辑保留。

## 2. Telegram 卡片

[examples/v3_market_sample.txt](examples/v3_market_sample.txt) 是真实生成样例。每单的格式严格如下：

```text
[策略单]1
[品种] ETH
[风格] 日内
[方向] 多
[模式] 挂单
[位置] 1592.64
[止损] 1583.08
[止盈] 1606.98
```

顶部只有几行必要信息：

```text
天赐 V3｜全市场扫描｜4个单点位
扫描时间｜交易所｜全市场N只｜评优池M只
评分：ETH xx｜BTC xx｜非ETH/BTC第1 xx｜非ETH/BTC第2 xx
★当前最高观察：分数最高品种 分数/100
硬门槛：x/4通过——其余/全部仅观察
盈亏比固定1:1.5，单一TP1；仅研究复核
```

底部固定声明：

```text
[以上策略，仅供参考，不构成投资建议，操作带止盈止损+严格仓位管理]
```

- 每张卡只有你指定的8行：策略单编号、品种、风格、方向、模式、位置、止损、止盈。
- **单一TP1=1.5R，盈亏比锁定1:1.5**；不设TP2、不设2R延伸、不发光量/评分拆解/4H长段。
- `[位置]`是**单点**，不再写±1%范围。
- `[风格]`固定日内；`[模式]`固定挂单。
- 若硬门槛不是4/4通过，顶部必须显示 `0/4通过——全部仅观察，不直接挂单` 或通过的品种；隐藏门槛会误导。

## 3. 自动推送流程

1. `scan.yml` 保留 `*/15 * * * *` 定时和 `workflow_dispatch` 手动按钮。
2. 每次先跑全仓测试，再执行全市场 `crypto-radar scan`；不再使用旧 `--notify telegram` 三条长消息。
3. `tianci_v3_market.py --from-json reports/latest.json --notify telegram` 生成四单；同15分钟窗口不重复发。
4. 立即推送可用 `workflow_dispatch` 勾选 `force_push`，忽略15分钟冷却；`test_message` 只发Telegram测试。
5. `.github/workflows/tianci-v3.yml` 已恢复自动：每15分钟定时 + 全市场扫描成功后 `workflow_run` 兜底 + 保留手动按钮；它运行的是旧V2严格诊断（BTC/ETH），会另外发送严格诊断消息，不是四单V3卡。
6. 当前 `.github/workflows/tianci.yml`（旧V2 1模式）也处于启用状态，带每5分钟定时。如果不想同时收到旧V2消息，需要在Actions里停用它。
7. V2严格诊断只有在确实通过全部硬门槛时，才会给候选加★并写“★当前最高观察”；观望消息只写“四单中相对最高分（未过门槛，无方向含义）”，不展示“当前最高观察”候选段。四单同时包含多空观察候选，最高分翻转不是方向信号。

## 4. 测试与运行

```bash
python -m unittest discover -s tests -q
python -m crypto_radar scan --min-volume 5000000 --workers 8 --output-dir reports --min-loss-pct 120 --max-loss-pct 200 --account-equity-usdt 10000 --margin-per-trade-usdt 100 --limit-4h 150 --limit-1h 200 --limit-15m 250 --limit-5m 300
python tianci_v3_market.py --from-json reports/latest.json --output-dir reports --notify telegram --state-file .tianci_v3_market/state.json --report-minutes 15
```

全仓 **74项测试通过**，包含：固定四单（ETH、BTC、非ETH/BTC评分前2）；单点位置、单一TP1=1.5R、固定日内/挂单、星标跟随最高分；门槛状态；15分钟去重；强制手动发送；OKX taker-volume 列序修复；V2严格诊断观望消息无星标、正式提醒才保留星标。

## 5. 边界

- V3评分是规则匹配度，不是历史胜率；脚本没有样本外胜率回测，不会承诺80%。
- `硬门槛：0/4通过` 的卡只能复盘观察，不能把“策略单”当可直接下单。
- 原模型只有单一TP1=1.5R；此前为了套两档模板加过2R延伸，已经撤掉。保证金±收益换算也不在简化卡里显示。
- 4H/1H/15M/5M 的详细分析仍保留在扫描产物 `latest.md` / `latest.json`（Actions artifact），只是不再塞进Telegram简化卡。
- 200x杠杆的强平、维持保证金、手续费、资金费、滑点尚未进入纯毛利仓位计算；不能把账面止损当真实可承受损失。
