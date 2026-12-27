# 天赐 V3 · 全市场三品种策略卡

**自动入口：** `.github/workflows/scan.yml`（`crypto-radar scheduled scan`）
**全市场扫描：** `crypto-radar scan` 分析全部活跃 USDT 永续，再调用 [tianci_v3_market.py](tianci_v3_market.py) 推送 **3 张策略卡**。
**只读：** 不连接账户、不下单；评分不是胜率或收益保证。

## 1. 推送原则

每轮固定三张策略卡：

1. **ETH**（固定）
2. **BTC**（固定）
3. **非 ETH/BTC 的全市场评分最高品种**（额外高分观察）

因此无论 BTC/ETH 是否排进前五，都会出现在推送里；第三张只取全市场最高分，不再用4H过滤把它换掉。每张卡上都单独标明 `4H方向`、`1H结构/支撑压力`、`15M区间`、`5M位置` 和 `[执行状态]`，高分与“是否通过硬门槛”分开看。

`V3评分` 使用雷达观察评分（0–100），就是之前你看到的 75/100、83/100 那个分。七项固定权重：历史转折点/针头25、流动性/诱多诱空20、4H/1H趋势15、ICT15、成交量/MACD10、道氏/K线10、斐波那契5。`V2严格层`（BTC/ETH固定点数）只是单独的手动诊断项，不再充当V3主分；29分不会再被拿来当整张V3卡片的评分。

## 2. 推送模板（按你给的策略格式）

[examples/v3_market_sample.txt](examples/v3_market_sample.txt) 是一份真实生成的完整样例；单张卡结构如下：

```text
策略1 12/27
[品种] ETH
[风格] 短线
[方向] 多
[模式] 易币全仓/分仓模式挂单
[入场位置] 1592.64±1%（1576.71—1608.57）
[止损] 1583.08
[止盈] 1606.98|1611.76
[仓位] 1%（200倍杠杆）
优先第一止盈位，格局的记得减仓推保护
[评分] V3 82/100（强候选·待确认）
[执行状态] 未过全部硬门槛，仅观察

4H方向：震荡偏多（bias +0.33）｜...
1H结构：...｜压力 ...｜支撑 ...
15M区间：...—...｜位置 82%｜...
5M位置：短线走强

触发：深度回调至1592.64附近...
失效：15M收盘跌破1587.86取消，不反手
未过硬门槛：
• ...
评分拆解：历史/针头24 + 流动性12 + ... = 82
仓位参考：单次保证金100U × 200x = 名义20000U｜止损120.05U｜止盈180.08U

（ETH、BTC、最高分补充三张卡，最后统一声明：以上策略，仅供参考，不构成投资建议，操作带止盈止损+严格仓位管理）
```

- **TP2 是按 2R 延伸的参考目标**，TP1仍是第一目标；原扫描模型只有单一TP1，模板需要两档，因此把2R扩展显式标注出来，不伪装成原模型目标。
- **入场位置 ±1%**：由模板的 `±1（1%）` 解释成单点价上下1%的挂单容差，并直接写出上下界。它仍是条件挂单，不是现价市价进场。
- **止损/仓位/名义**来自每币 EasiCoin 最大杠杆与100U单次保证金的规则；未计手续费、资金费、滑点、真实强平。
- `[执行状态] 未过全部硬门槛，仅观察` 时，即使评分高也不应直接挂单；只有该状态显示“已过全部硬门槛”才通过此层的所有门。

## 3. 自动推送流程

1. `scan.yml` 的 `*/15 * * * *` 定时和手动按钮保留；`test_message=true` 仅发Telegram测试。
2. 每次运行先跑全仓测试，再执行 `crypto-radar scan` 扫描全部活跃USDT永续（最近实测234只、评优池73只，数量会随交易所变动）。
3. 扫描完成后 `tianci_v3_market.py --from-json reports/latest.json --notify telegram` 推送三张策略卡；同15分钟窗口不重复发，通知状态由 `.tianci_v3_market/state.json` + Actions cache 保存。
4. 原 `.github/workflows/tianci.yml`（旧V2）和 `.github/workflows/tianci-v3.yml`（旧V3指标诊断）均已停用，不会再有旧的29/38分卡片插进来。
5. 旧 `scan.yml` 自己的三条 `--notify telegram` 已移除，避免和V3卡片重复。

## 4. 其他修复

- 修复 OKX `/rubik/stat/taker-volume` 的 `[ts, sellVol, buyVol]` 列序：之前买/卖读反，已改为正确映射并加测试。
- 修复 `operation/narrative` 对所有未过闸门单都写“4H方向硬否决”的文案；顺4H但被追单/结构阻挡/时序否决时会正确写“硬门槛未通过”。
- `scanner` 增加 `required_symbol_details`（保证BTC/ETH详情始终存在）和 `direction_aligned_top_details` 供后续筛选。
- 本地和Actions均保持只读；不提供账户/下单接口。

## 5. 测试与运行

```bash
python -m unittest discover -s tests -q
python -m crypto_radar scan --min-volume 5000000 --workers 8 --output-dir reports --min-loss-pct 120 --max-loss-pct 200 --account-equity-usdt 10000 --margin-per-trade-usdt 100 --limit-4h 150 --limit-1h 200 --limit-15m 250 --limit-5m 300
python tianci_v3_market.py --from-json reports/latest.json --output-dir reports --notify telegram --state-file .tianci_v3_market/state.json --report-minutes 15
```

全仓 **70项测试通过**，包含：三张卡必须固定包含 ETH、BTC 和最高分非ETH/BTC品种；你的模板字段、2R止盈、触发/失效、未过硬门槛、评分拆解和仓位参考；同15分钟窗口去重；OKX主动买卖字段顺序；缺失BTC/ETH详情直接报错而不是偷偷少发。

## 6. 边界

- 评分是规则匹配度，不是概率；不保证盈利。
- 需要过所有硬门槛才算可执行；大多数时候显示“未过全部硬门槛，仅观察”。这是有意的风险控制，不是为了把分数做成高信号。
- 卡片包含候选点位，不表示当时直接进场；触发条件、失效线、追单/结构阻挡和时序都需满足。
- 历史资金费率/真实强平/手续费滑点未完整进入信号评分；V2严格分和雷达V3分不是同一套模型。
