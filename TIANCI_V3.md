# 天赐 V3 · 全市场多周期扫描与清晰推送

**自动入口：** `.github/workflows/scan.yml`（`crypto-radar scheduled scan`）  
**全市场扫描：** `crypto-radar scan` 分析全部符合条件的 USDT 永续，再调用 [tianci_v3_market.py](tianci_v3_market.py) 生成并推送一张清晰的 V3 卡片。  
**只读：** 不改账户、不下单；评分不是胜率或收益保证。

## 1. 这次改了什么

上一版 V3 把 **V2严格复核分（BTC/ETH的29分）** 当成 V3 的主分数，又只覆盖 BTC/ETH，导致“全市场没有扫描、分数低得没参考价值、推送冗长”的问题。现在改为：

- **全市场都扫描**：优先评优池和全市场评分榜，不再只发 BTC/ETH。最近实测扫描 234 个永续、评优池73个（数量随交易所变化）。
- **V3主评分 = 雷达观察评分（0–100）**：就是此前你能看到的 75/100、83/100 那条“模型分”。七项权重固定，分项一并给出：
  `历史转折点/针头25 · 流动性/诱多诱空20 · 4H/1H趋势15 · ICT订单块/FVG15 · 成交量/MACD10 · 道氏/K线10 · 斐波那契5`。
  评分是**观察排序**，高分不等于自动可执行；执行闸门单独列出，不能再拿V2的29分冒充V3主分。
- **先按4H定方向**：V3选择观察候选时先过滤 `trend_aligned=true`（4H方向与候选一致），再按分数/流动性排；全市场原始最高分若逆4H，卡片会透明标出「未过硬门槛」，不把它叫首选。
- **按你的顺序展示**：① 4H方向 → ② 1H结构 + 支撑/压力 → ③ 15M区间/位置 → ④ 5M精准入场（单点、止损、止盈、盈亏比、触发、失效）→ 未过硬门槛、评分拆解、仓位参考。
- **V2严格层只作为独立闸门提示**：`tianci_v3.py` 保留为手动严格诊断工具，V2严格分（例如29）不再拿来当全市场主分数。V2仅是BTC/ETH的固定点数独立复核。
- **修复OKX主动买卖字段顺序**：`/rubik/stat/taker-volume` 返回 `[ts, sellVol, buyVol]`；以前把买/卖读反，导致方向与CVD对齐误判。已修复并加测试。
- **修复闸门文案**：顺4H但被其他条件否决时不再写「4H方向硬否决」，改为「硬门槛未通过」。

## 2. V3推送长什么样（真实样例）

[examples/v3_market_sample.txt](examples/v3_market_sample.txt) 是真实云端/独立扫描生成的一条；结构为：

```text
天赐 V3｜全市场多周期扫描
时间｜行情源｜全市场N只｜评优池M只

全市场评分前5：...
4H顺势方向前5：...

★ 4H顺势最高分观察｜BCHUSDT · 回踩确认多 · 做多
V3评分 79/100（强候选·待确认）
执行状态：未过全部硬门槛，仅观察
① 4H方向｜上涨趋势（bias +0.38）...
② 1H结构｜...；压力 ...｜支撑 ...
③ 15M区间｜...—...｜位置 ...%
④ 5M精准入场｜单点 ...；止损 ...｜止盈 ...｜盈亏比 ...
   触发：...
   失效：...
未过硬门槛：...（逐条列表）
评分拆解：... = 79
仓位参考：保证金×杠杆=名义仓位...
V2严格层（BTC/ETH）：观望...
```

## 3. 自动检测与推送流程

1. `scan.yml` 保留原有 `*/15 * * * *` 定时与手动按钮；`test_message=true` 仍只测试 Telegram。
2. 定时/手动进入后先跑仓库全量测试（`python -m unittest discover -s tests -q`），再执行全市场 `crypto-radar scan`；**不再使用旧的 `--notify telegram` 三条冗长消息**。
3. `tianci_v3_market.py --from-json reports/latest.json --notify telegram` 生成一张清晰卡片，状态文件 `.tianci_v3_market/state.json` 通过 Actions cache 恢复/保存；同一个15分钟窗口不重复发。
4. 原 `.github/workflows/tianci.yml`（旧V2）schedule 已禁用；`.github/workflows/tianci-v3.yml` 已改为**手动 V2严格诊断**，不再自动重复推送。
5. 失败时不会默默发假信号：方案未过闸门会写原因；数据/字段错误会明确标注；无顺势候选时仍会推送全市场评分和观察名单，状态为「观望」。

## 4. 怎么运行、测试与回放

```bash
python -m unittest discover -s tests -q
python -m crypto_radar scan --min-volume 5000000 --workers 8 --output-dir reports --min-loss-pct 120 --max-loss-pct 200 --account-equity-usdt 10000 --margin-per-trade-usdt 100 --limit-4h 150 --limit-1h 200 --limit-15m 250 --limit-5m 300
python tianci_v3_market.py --from-json reports/latest.json --output-dir reports --notify telegram --state-file .tianci_v3_market/state.json --report-minutes 15
python tianci_v3.py scan --exchange auto --output-dir reports-v3   # 仅手动V2严格诊断，不是日常推送
python replay_dual.py --timestamps 81 --output-dir reports-v3
```

- V3专属旧测试29项 + 全市场卡片/字段修复7项，加上原测试，**全仓70项通过**。
- 所有K线为已收盘数据；V3把 `closed_candle_counts`、数据源、扫描时间保留在 `latest.json`。
- V2严格层窗口 4H150/1H200/15M250/5M300，原V2标准窗口120–200，故称适配版；V3雷达层窗口同。
- 历史回放：双所324评估/1296候选/2个stage3/0合格（2026-12-27 16:00–16:01快照；不同时刻数据会变）。这不是收益回测。

## 5. 仍需验收的边界

- **V3评分无历史胜率校准**：它是规则匹配度与观察排序，不是概率；不能因为79分就认定会盈利。
- **执行闸门仍很严格**：`无合格候选` 时页面会写仅观察；是否放行交易由你决定，系统无自动下单。
- **风险口径**：雷达自定义层使用逐币 EasiCoin 最大杠杆和120%–200%保证金止损，尚未把手续费、资金费、真实强平引擎全量纳入；它不是实盘报单系统。
- **V3全市场实现复用现有雷达分析**：包括ICT/订单块等规则近似、无逐档清算热力图；这些是已知模型局限。
