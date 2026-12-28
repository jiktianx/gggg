# 天赐 V3 · 全网扫描恢复独立三消息

**已恢复的自动入口：** `.github/workflows/scan.yml`（全网扫描）。`tianci-v3.yml`（BTC/ETH V2严格诊断）继续独立发送，二者不合并成一条。**只读，不连接账户，不下单。**

## 1. 全网扫描怎么发

每轮全市场扫描后，由原有 `crypto-radar scan --notify telegram` 路径**分开发送三条完整消息**：

1. **全市场最优**（当前全市场最优观察单）
2. **ETHUSDT 专单**
3. **BTCUSDT 专单**

每一条都是原版完整格式：单点入场、止损止盈、EasiCoin该币最大杠杆、保证金亏损/收益与仓位、触发条件、失效条件和 **AiCoin清算段**。不是四张卡片合并，也不再由 `tianci_v3_market.py` 汇总成一条。

示例（实际消息字段；不同时间价格数字会变）：

```text
【BTCUSDT 专单｜仅研究，不构成交易建议】
BTCUSDT · 深度回调多 · 做多
现价 ...；模型分 .../100（...）
单点入场 ...｜止损 ...｜止盈 ...
EasiCoin该币单仓最大杠杆 200倍：...
保证金止损区间 ...
仓位：本金 10,000 USDT｜单次保证金 100 USDT｜...
止损预计亏损 ... USDT（账户 -...%）；止盈预计盈利 ... USDT（账户 +...%）
触发条件：...
失效条件：15分钟收盘跌破 ... 则逻辑失效，取消该方案，不立即反手。
AiCoin清算：AiCoin OKX BTC 永续 · 10/25/50/100 倍估算：...
当前操作：观望等待确认。数据时间：...
```

如果 V2 严格层给出了全局复核行，旧 `best_order_message` 会在标题前附加 V2 复核结论；这不会改变独立三消息的发送方式。固定专单不会因 `--alert-min-score` 被过滤。

## 2. 自动流程

- `.github/workflows/scan.yml`：**每5分钟检查一次，全市场扫描 + 三条独立 Telegram 消息**（全市场最优 / ETH专单 / BTC专单）；使用独立并发组串行运行，避免扫描重叠造成重复推送。
- `.github/workflows/tianci-v3.yml`：BTC/ETH 的 V2 严格诊断，每5分钟检查一次；观察简报冷却5分钟。新开单告警仍保留150秒时效守卫，观察简报可在最新已收盘5M K线年龄不超过285秒时更新，避免 GitHub 调度延迟导致整轮静默。
- `.github/workflows/tianci-review.yml`：独立的 V3-R 只读复核任务，不是全网扫描的合并推送。
- `tianci_v3_market.py` 仅保留为手动预览四张简化卡的工具，**不再被自动工作流调用**。它的 `--notify telegram` 也不能从自动流程触发。
- `.github/workflows/tianci.yml` 旧 V2 历史入口仍可由仓库 Actions 管理；如不想收到旧消息，需要单独停用该 workflow。

## 3. 参数与边界

- 仍使用用户最新指定窗口：`4H150 / 1H200 / 15M250 / 5M300` 根已收盘K线；原 V2 基准是每周期 120–200 根，因此 V2 层标注“适配版”。
- 全网扫描继续使用雷达观察评分和雷达保证金百分比模型；BTC/ETH V2严格层固定点数属于独立复核层，两者不能混算。
- 原格式里的 `盈亏比固定1:1.5、单一TP1` 保持；此前四卡版才有的“四单合写”和“策略单编号”不再自动发送。
- 未计手续费、资金费、滑点，强平/维持保证金未进纯毛利模型。只读研究，不构成投资建议。
- V2严格诊断观望时，`★`只标该轮四单中的相对最高分，并明确写“未过门槛、无方向含义”；不再把候选称为“当前最高观察”，也不展示最高候选的触发段。只有通过全部硬门槛的正式提醒才使用“★当前最高观察”。
- V3严格层入场价按整数挂单口径取整（做多支撑向下取整、做空压力向上取整），止损/止盈仍按V2固定点数；支撑/压力展示也使用同一整数价位。评分与阶段在取整后的入场价上重新计算，避免展示价与规则价不一致。
- 全市场扫描的三条推送中，BTC/ETH 的入场、止损、止盈同样按整数挂单价取整（做多向下、做空向上）；风险距离按整数值数重算，保持原保证金止损区间与≥1:1.5盈亏比。其他币种保留各自交易所最小价格变动（tick）精度，不强制取整，避免低价币失真。

## 4. 测试

```bash
python -m unittest discover -s tests -q
```

新增工作流防回归测试：`.github/workflows/scan.yml` 必须保留 `--notify telegram`、`--alert-min-score 0`、`--notify-symbols ETHUSDT,BTCUSDT`，且不得再调用 `tianci_v3_market.py`、不得生成合并卡状态文件；`scan.yml` 的5分钟 cron 与 BTC/ETH 整数挂单口径、`tianci-v3.yml` 的5分钟 cron、5分钟简报间隔与 `--brief-max-age-seconds 285` 均有测试覆盖。

## 5. 三个机器人分别负责什么

已创建 V3 专用机器人 **[@tianci_v3_alerts_bot](https://t.me/tianci_v3_alerts_bot)**（名称：天赐 V3 通知），并设置 Secrets `V3_TG_BOT_TOKEN` 与 `V3_TG_CHAT_ID`。**但不能让它把原 `JiktianxCryptoRadarBot` 顶掉。** 现在按工作流拆分：

| 工作流 | 机器人 / Secret | 发送内容 |
|---|---|---|
| `.github/workflows/scan.yml` | [JiktianxCryptoRadarBot](https://t.me/JiktianxCryptoRadarBot) · `TELEGRAM_BOT_TOKEN` | 全网扫描的三条独立完整消息：全市场最优、ETHUSDT 专单、BTCUSDT 专单 |
| `.github/workflows/tianci-v3.yml` | [@tianci_v3_alerts_bot](https://t.me/tianci_v3_alerts_bot) · `V3_TG_BOT_TOKEN` | BTC/ETH 的 V2 严格诊断；未配置时回退 `TELEGRAM_BOT_TOKEN` |
| `.github/workflows/tianci.yml` | 旧的“天赐”机器人 · `TG_BOT_TOKEN` | 旧的1模式历史监测 |

`scan.yml` **不再**优先读取 `V3_TG_BOT_TOKEN`；`tianci-v3.yml` 继续优先使用它。这样原 `JiktianxCryptoRadarBot` 继续收到全市场三条消息，专用 V3 机器人继续发送严格诊断，两个都会用。`V3_TG_CHAT_ID` 已加入两个 Telegram 账号的私聊 ID（逗号分隔），两个账号都已启动新机器人并收到绑定测试；后续严格诊断消息会同时发送给两个账号。`tianci-review.yml` 目前由仓库手动禁用，不属于当前自动推送。
