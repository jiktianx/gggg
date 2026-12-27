# 天赐 V3 · V2严格层自动复核与推送

**状态：** 已接入本仓库的 GitHub Actions，工作流 `.github/workflows/tianci-v3.yml`。只读公开行情，不下单、不接账户。  
**入口：** [tianci_v3.py](tianci_v3.py)；**回放：** [replay_dual.py](replay_dual.py)；**测试：** [tests/test_tianci_v3.py](tests/test_tianci_v3.py)。

## 1. 它做什么

它把**原 V2 严格层**与**雷达观察层**彻底分开：

- 严格层沿用 `crypto_radar/v2.py` 的冻结规则，只覆盖 BTC/ETH：
  - BTC：止损350点、TP1 600点、TP2 750点；
  - ETH：止损12点、TP1 20点、TP2 25点；
  - 100分七项权重、75分门槛、4H结构+EMA同向、1H反向延续否决、清扫→15M收回→独立5M首次复测、止损包极值、TP1前阻挡等硬过滤。
- 只有 `valid=True && qualified=True && selected.ok=True && stage==3` 的 `selected` 才可能进 `alert_payload.plans`；`best`、落选候选和未通过硬条件行永远只是观察层。
- 全市场雷达的 EasiCoin 百分比止损/仓位、AiCoin 清算段、自定义评分属于**另一个观察层**，不混入 V2 分。

原有 V2 默认窗口是每周期120–200根；本仓库/用户最新口径为 **4H150 / 1H200 / 15M250 / 5M300**。这被明确标为“适配版窗口”，不宣称与最初基准完全一致。

## 2. 自动检测与推送

工作流 `天赐 V3 · 自动复核与推送`：

- 定时：`1-59/5 * * * *`（每5分钟触发是名义值；GitHub 实际可能延后/合并）；
- 兜底：`workflow_run` 在既有的 `crypto-radar scheduled scan` 完成后自动触发 V3（该 cron 已运行很久）；同一通知窗口受状态缓存的最小间隔约束，不会和 schedule 重复刷屏；
- 手动：Actions → `tianci-v3.yml` → Run workflow；`test_message=true` 只发一条 Telegram 连通性测试，不读取行情；
- 取数：`--exchange auto`（优先 Binance，所有标的无效才回退 OKX）；
- 频率：每15分钟窗口最多一条**V2完整点位卡**简报；出现新的、满足全部硬条件的 `selected` 时立即推送一次“严格层通过”提示，并通过稳定 `plan_id` 去重；没有合格方案时仍显示四个单点、关键位、触发与失效，超时旧信号不补发。
- 每条推送保留“开单分析·完整版1模式”的读法：5M收盘、数据源/年龄、4H/1H/15M/5M结论、支撑压力、四个单点的**入场/止损/TP1/TP2/评分/阶段/距现价**、最高候选的**触发/失效/未通过原因**，不再只发一行分数或一句观望。

在 GitHub Actions 中使用的 Secrets 名称（不输出其值）：

- `TELEGRAM_BOT_TOKEN`：与新版雷达共用的 Bot；
- `TELEGRAM_CHAT_ID`，回退 `TG_CHAT_ID`。

定时任务把通知去重状态存到 `.tianci_v3/state.json`，通过 Actions cache 跨运行恢复。缓存丢失时最多补发一次当前简报，不影响只读数据或原扫描。工作流不写仓库，只上传 `reports-v3/` artifact（14天）。

### 手动命令

```bash
python tianci_v3.py scan --exchange auto --output-dir reports-v3
python tianci_v3.py scan --exchange auto --output-dir reports-v3 \
  --notify telegram --state-file .tianci_v3/state.json --report-minutes 15
python tianci_v3.py test-telegram
python -m unittest discover -s tests -q
python replay_dual.py --timestamps 81 --output-dir reports-v3
```

输出：`reports-v3/v3_latest.md`（中文复核）与 `v3_latest.json`（完整证据）；通知流程另外保留实际发送的 `v3_latest_telegram.txt`。
实际 16:38 发送的完整版样例：[examples/v3_telegram_sample.txt](examples/v3_telegram_sample.txt)。

## 3. 关键守卫（与旧实现相比新增/修正）

1. **150秒新鲜度硬闸门**：`cut_ms` 是已收盘5M边界，网络请求结束后才计算 `decision_ms`。年龄超过150秒或跨5M只列 `qualified_plans`，不允许 `ALERT`、不补发旧信号。
2. **同根K线歧义**：同一根5M同时触及入场与止损/目标时，OHLC 无法判定先后，状态为 `AMBIGUOUS`，不算干净成交、TP或止损。
3. **资金费率**：Binance 与 OKX 当前 Funding 都读取并检查3分钟时效；缺失或过期明确标记，不伪装成0。
4. **auto 回退**：Binance 全标的无有效结果时切换到 OKX，并记录 `fallback_notes`。
5. **全局唯一**：按规则分高、距离入场近、symbol排序，只推送第1名合格候选；其余合格候选仍在 `suppressed_other_qualified` 供审计。
6. **测试**：仓库全量测试通过（含29项 V3 专属测试：时效边界、择优、资金、同根歧义、扫描、Telegram去重、跨窗口冷却）。

## 4. 必须保留的边界

- 规则分是规则匹配度，不是胜率；没有历史胜率校准、没有收益/胜率回测。
- 仅闭合K线；未计手续费、资金费、滑点、真实强平和实时守卫。
- 原 `crypto-radar scheduled scan` 的全市场观察与 V3 严格层是两条线；V3 不把雷达自定义高分当 V2 合格。
- 旧 `.github/workflows/tianci.yml` 文件保留作回滚；它的 schedule 在 V3 首次验证成功后已禁用，避免两份 V2 严格层都推送。旧 `crypto-radar scheduled scan` 观察层仍 active。
- 仅研究复核，不构成投资建议；没有任何账户或下单接口。

## 5. 线上验收记录（2026-12-27）

- 部署提交：`1b79812`（新增 `tianci_v3.py` / `replay_dual.py` / `tests/test_tianci_v3.py` / 本文件 / 新工作流；旧 V2 与雷达源码未改）。
- 仓库全量测试：**63 项通过**（原有34项 + V3专属29项）。
- Telegram 测试（workflow_dispatch `test_message=true`）：[run 52080065388](https://github.com/jiktianx/gggg/actions/runs/52080065388) 成功，日志 `telegram_test_sent=true`。
- 第一次真实自动扫描：run 52080124737 成功；GitHub runner 上 Binance 返回 HTTP 451，V3 **实际回退到 OKX**，取到 BTC/ETH 两个有效结果，数据年龄77.1秒，`action=WAIT`（没有合格候选），`telegram_sent=brief`。报告附件已上传。
- 去重验证：同一窗口再次 dispatch（run 52080187984）成功，`telegram_sent=none (dedupe/within brief slot)`，缓存状态被正确恢复。
- 版式修复（按用户16:36反馈）：撤回上一版简略播报，恢复 V2 完整点位卡（commit `2175d69`）；run 52082616649 成功，`telegram_sent=brief`。该轮因距5M收盘237秒 > 150秒而明确“观望/不补发旧信号”，但保留了全部候选点位供研究阅读。
- 自动接力验证：雷达的完成事件（run 52082823558）自动触发了 V3 的 workflow_run（run 52082887496，event=`workflow_run`，成功）；V3 轮年龄86.7秒、有效数据、`action=WAIT`（没有合格候选），并因15分钟冷却返回`telegram_sent=none`。这证明即使 GitHub 的 schedule 排队，仍有事件驱动的自动复核链路。
- 旧 `天赐 · 1模式自动监测 V2` workflow：在 V3 验证成功后由 Actions 设置 **disabled_manually**；文件未删，需要时可手动重新启用。原 `crypto-radar scheduled scan` 保持 active。
- `schedule: "1-59/5 * * * *"` 已注册且 workflow 为 active；GitHub 对 scheduled workflow 有排队延迟（该仓库历史实测约35–50分钟），实际定时触发时间以 Actions 运行记录为准，不等同于“每5分钟必跑”。手动 dispatch 已完整验证扫描→Telegram→artifact→状态缓存全链路。
