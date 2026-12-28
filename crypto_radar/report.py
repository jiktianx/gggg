from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any

from .analysis import fmt_price, price_decimals
from .aicoin import selected_summary
from .models import Plan, SymbolAnalysis
from .v2 import render_v2_panel


SCORE_MAX = {
    "历史转折点与针头位置": 25,
    "流动性清扫与诱多诱空": 20,
    "4小时及1小时趋势结构": 15,
    "ICT订单块与FVG缺口": 15,
    "成交量与MACD动能": 10,
    "道氏理论及K线形态": 10,
    "斐波那契辅助验证": 5,
}


def _md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", "<br>")


def _pct(value: float) -> str:
    return f"{value:+.2f}%"


def _side_cn(side: str) -> str:
    return "做多" if side == "long" else "做空"


def _trigger_bullets(plan: Plan, tick: float) -> list[str]:
    e = fmt_price(plan.entry, tick)
    s = fmt_price(plan.stop, tick)
    inv = fmt_price(plan.invalidation_price, tick)
    if plan.kind == "回踩确认多":
        return [
            f"先下探 {e} 下方，完成近端低点流动性清扫；",
            f"15分钟重新收复 {e}，并出现放量止跌反转结构（长下影/看涨吞没，MACD 金叉或底背离）；",
            f"回踩不破 {e} 再考虑；未收回不接飞刀。",
        ]
    if plan.kind == "深度回调多":
        return [
            f"深度回调至 {e} 附近，出现明显承接；",
            "15分钟形成放量长下影/阳线吞没，且 MACD 底背离或金叉；",
            f"二次回踩不破 {e} 才考虑；若15分钟收盘跌破 {inv}，取消方案。",
        ]
    if plan.kind == "反弹受阻空":
        return [
            f"反弹至 {e} 附近，出现假突破或长上影；",
            "5分钟结构转空，反抽无法重新站稳该单点；",
            f"15分钟收盘站上 {inv} 则逻辑失效，不追空。",
        ]
    return [
        f"先向上清扫 {e} 附近前高流动性；",
        f"随后快速跌回 {e}，形成 2B 假突破；",
        f"15分钟二次反抽受阻才考虑；15分钟收盘站上 {inv} 则逻辑失效。",
    ]


def _level_rows(a: SymbolAnalysis) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    pressure_roles = ["高周期压力", "第二压力", "近端压力"]
    for i, lvl in enumerate(reversed(a.levels_above[:3])):
        role = pressure_roles[min(i, len(pressure_roles) - 1)]
        rows.append((role, fmt_price(lvl.price, a.tick_size), "、".join(lvl.sources) or "摆动点聚类"))
    rows.append(("当前价", fmt_price(a.price, a.tick_size), "最新公开成交价"))
    sup_roles = ["第一支撑", "关键支撑", "深度支撑", "大级别支撑"]
    for i, lvl in enumerate(a.levels_below[:4]):
        rows.append((sup_roles[i], fmt_price(lvl.price, a.tick_size), "、".join(lvl.sources) or "摆动点聚类"))
    return rows


def _fib_block(a: SymbolAnalysis) -> str:
    best = a.watch
    if best is None:
        return "无可用方案。"
    leg = a.fib.get("down" if best.side == "short" else "up")
    if not leg:
        leg = a.fib.get("down") or a.fib.get("up")
    if not leg:
        return "5分钟窗口内未检测到满足振幅门槛的斐波那契摆动腿，本期不对该指标赋分。"
    down = leg["direction"] == "down"
    label = "斐波那契反弹测算" if down else "斐波那契回撤测算"
    if down:
        intro = f"以 5 分钟约 {fmt_price(leg['high'], a.tick_size)}—{fmt_price(leg['low'], a.tick_size)} 的下跌波段计算反弹："
    else:
        intro = f"以 5 分钟约 {fmt_price(leg['low'], a.tick_size)}—{fmt_price(leg['high'], a.tick_size)} 的上涨波段计算回撤："
    lines = [f"**{label}**", "", intro, "", "| 比例 | 对应位置 | 距当前价 |", "|---|---:|---:|"]
    nearest = None
    for ratio, level in leg["levels"].items():
        if ratio == 1.0:
            name = "100%"
        else:
            name = f"{ratio * 100:.1f}%"
        d = level - a.price
        lines.append(f"| {name} | {fmt_price(level, a.tick_size)} | {d:+.{price_decimals(a.tick_size)}f} |")
        if nearest is None or abs(d) < abs(nearest[1]):
            nearest = (ratio, d)
    if nearest:
        lines.extend(
            [
                "",
                f"当前价最接近 **{nearest[0] * 100:.1f}%** 位置，距离约 **{abs(nearest[1]):.{price_decimals(a.tick_size)}f}** 个报价单位。"
                "位置只是背景，不单独构成开单信号。",
            ]
        )
    return "\n".join(lines)


def render_markdown(a: SymbolAnalysis, meta: dict[str, Any], leaderboard: list[SymbolAnalysis]) -> str:
    tick = a.tick_size
    best = a.watch
    assert best is not None
    now_cst = meta.get("now_cst", "")
    now_utc = meta.get("now_utc", "")
    lines: list[str] = []
    add = lines.append
    add("# 加密雷达 × 天赐体系｜联合研究报告")
    add("")
    if best.gate_passed:
        add(f"> **雷达自定义模型顺势观察候选（不是天赐V2执行单）：{a.symbol} · {best.kind} · {fmt_price(best.entry, tick)}**")
    else:
        add(f"> **雷达本轮无顺势有效候选：观望（4H方向硬否决，不推送入场计划）**")
    add(">")
    add("> 本报告由规则化多周期扫描自动生成，仅用于研究推演与复盘训练，不构成交易建议，不保证收益，不会下单。")
    add("")
    add(f"**扫描时间：** {now_cst} / {now_utc}  ")
    add(f"**数据源：** {meta.get('exchange', 'Binance USDⓈ-M Futures')} 公共行情 REST（K线、24h ticker；资金费率/主动买卖视数据源可用性）  ")
    add(f"**覆盖：** 发现 {meta.get('universe_total', 0)} 个 USDT 永续；本轮分析 {meta.get('analyzed', 0)} 个；"
        f"评优池 {meta.get('eligible', 0)} 个（24h成交额 ≥ {meta.get('min_volume', 0):,.0f} USDT）  ")
    add(f"**杠杆口径：** EasiCoin该合约单仓最大杠杆 **{a.leverage:.0f}倍**（逐币读取，来源：{a.leverage_source}）；非统一杠杆。  ")
    add(f"**仓位口径：** 账户本金 **{a.account_equity_usdt:,.2f} USDT**；单次开仓保证金 **{a.margin_per_trade_usdt:,.2f} USDT**"
        f"（占本金 {a.margin_per_trade_usdt / a.account_equity_usdt * 100:.2f}%）；名义仓位 = 保证金 × 该币EasiCoin杠杆 = **{a.notional_per_trade_usdt:,.2f} USDT**。  ")
    kline_limits = meta.get("kline_limits")
    if not isinstance(kline_limits, dict):
        old_limit = meta.get("limit", 100)
        kline_limits = {tf: old_limit for tf in ("4h", "1h", "15m", "5m")}
    add(f"**K线口径：** 4H最多 {kline_limits['4h']} 根、1H最多 {kline_limits['1h']} 根、15M最多 {kline_limits['15m']} 根、5M最多 {kline_limits['5m']} 根；仅使用已收盘K线，不引用未来数据。  ")
    add("**口径分工：** 雷达分沿用用户定制的七项评分、逐币EasiCoin杠杆、保证金风险带与1.5R观察计划；"
        "天赐V2固定规则分、四阶段时序、硬否决和固定R另在独立复核层计算，二者不混用。")
    add("**评分定位：** 任一分数都是规则匹配度，不是胜率模型，不是 TradingAgents 官方结论；角色表为本地规则化模拟。")
    add("")
    lines.extend(render_v2_panel(leaderboard, meta))
    ai_items = [x for x in leaderboard if getattr(x, "aicoin", None)]
    if ai_items:
        add("## AiCoin清算热力图证据（公开页面关键清算档）")
        add("")
        add("> 来源为AiCoin公开`/liquidation-heatmap`页面的真实SSR关键档，不是编造的清算簇，也不冒充完整时间×价格矩阵。只作风险背景，不进入雷达评分。")
        add("")
        for item in ai_items[:5]:
            add(f"- **{item.symbol}**：{selected_summary(item.aicoin)}")
        add("")
    add("## 一、当前行情综合研判")
    add("")
    add("| 项目 | 自动分析结果 |")
    add("|---|---|")
    add(f"| 复盘参考价格 | {a.symbol} · **{fmt_price(a.price, tick)}** |")
    for tf in ("4h", "1h", "15m", "5m"):
        st = a.timeframes[tf]
        add(f"| {tf.upper()} 趋势 | {st.label}（趋势分 {st.bias:+.2f}） |")
    add(f"| 主要交易方向 | **{a.primary_direction}** |")
    add(f"| 当前操作 | **{a.operation}** |")
    add(f"| 优先观察点位 | **{fmt_price(best.entry, tick)} {best.kind}** |")
    add("")
    add(a.narrative)
    add("")
    add("## 二、多周期结构分析")
    add("")
    add("| 周期 | 裸K结构与均线 | 趋势判断 |")
    add("|---|---|---|")
    for tf in ("4h", "1h", "15m", "5m"):
        st = a.timeframes[tf]
        add(f"| {tf.upper()} | {st.structure_text}；RSI {st.rsi:.1f} | {st.label} |")
    add("")
    pa = getattr(a, "price_action", None)
    if pa:
        add("### 裸K价格行为读数（研究观察；本轮不改分数/闸门/推送）")
        add("")
        add(f"**背景：** {pa.get('context', '')}。以下只描述已收盘K线行为，不把单根K线当买卖指令。")
        add("")
        add("| 周期 | 最新收盘K行为 | 回调阶段 | 突破/失败突破状态 | 最近10根顺势K占比 | 跟随确认 |")
        add("|---|---|---|---|---:|---|")
        for tf in ("4h", "1h", "15m", "5m"):
            row = pa["timeframes"][tf]
            tags = "、".join(row["latest_closed_candle"].get("tags", [])) or "普通K线"
            add(f"| {tf.upper()} | {tags}；收盘位置 {row['latest_closed_candle']['close_position']:.2f} | "
                f"{row['pullback']['label']}，深度 {row['pullback']['depth_pct']:.2f}% | "
                f"{row['breakout_state']} | {row['last10_trend_bar_fraction']:.0%} | "
                f"{'同向跟随' if row['follow_through'] else '未确认'} |")
        add("")
        add("> H1/H2、L1/L2是对已确认波段后次级别回调枢轴的近似命名；当前仅作裸K背景证据，没有接入评分或松紧门槛。")
        add("")
    add("### 八步周期递进确认")
    add("")
    add("| 确认项目 | 自动分析结果 |")
    add("|---|---|")
    for label, value in a.eight_steps:
        add(f"| {label} | {value} |")
    add("")
    add("## 三、关键支撑压力与斐波那契")
    add("")
    add("| 类型 | 价位 | 依据 |")
    add("|---|---:|---|")
    for role, price, why in _level_rows(a):
        add(f"| {role} | {price} | {why} |")
    add("")
    add(_fib_block(a))
    add("")
    add("## 四、资金面、技术结构证据与加权评分")
    add("")
    s4, s1, s15, s5 = (a.timeframes[x] for x in ("4h", "1h", "15m", "5m"))
    add("### 4.1 多周期与量价资金面")
    add("")
    add(f"- **多周期：** 4H {s4.label}（bias {s4.bias:+.2f}，RSI14 {s4.rsi:.2f}，MACD柱 {s4.macd_hist:+.2f}）；"
        f"1H {s1.label}（bias {s1.bias:+.2f}，RSI14 {s1.rsi:.2f}，MACD柱 {s1.macd_hist:+.2f}）；"
        f"15M {s15.label}（bias {s15.bias:+.2f}，RSI14 {s15.rsi:.2f}）；5M {s5.label}（bias {s5.bias:+.2f}，RSI14 {s5.rsi:.2f}）。")
    add(f"- **成交量：** 5M最近3根均量/前20根均量={s5.volume_ratio:.2f}，1H={s1.volume_ratio:.2f}，4H={s4.volume_ratio:.2f}；"
        f"5M方向性成交额代理={s5.signed_volume:+.2f}，1H={s1.signed_volume:+.2f}。")
    if a.cvd_proxy is not None:
        add(f"- **主动买卖/CVD代理：** 近{a.oi_window.replace('×5m', '根5M')}主动买入占比 {a.taker_buy_ratio * 100:.2f}%，"
            f"CVD归一化代理 {a.cvd_proxy:+.3f}（+1=全主动买入，-1=全主动卖出）。来源：{a.derivatives_source}。"
            "注意：OKX按币种全合约聚合，不是单一合约逐笔CVD。" if a.provider == "okx" else
            f"- **主动买卖/CVD代理：** 近{a.oi_window.replace('×5m', '根5M')}主动买入占比 {a.taker_buy_ratio * 100:.2f}%，CVD代理 {a.cvd_proxy:+.3f}。来源：{a.derivatives_source}。")
    else:
        add("- **主动买卖/CVD：** 本轮数据源不可得，缺失项记0分，不用合成50%数据冒充真实资金流。")
    if a.funding_available and a.derivatives_source:
        add(f"- **资金费率：** {a.funding_rate * 100:+.4f}%（当前值）；正向=多头付费，反向=空头付费。")
    else:
        add("- **资金费率：** 本轮未取得或已过期，缺失项记0分，不猜测方向。")
    if a.open_interest_usd is not None:
        oi_chg = "暂无" if a.oi_change_pct is None else f"{a.oi_change_pct:+.2f}%"
        add(f"- **OI持仓量：** 名义持仓 {a.open_interest_usd:,.0f} USD；近{a.oi_window}变化 {oi_chg}。"
            "OI与价格同向上升通常表示新增资金；OI下降可能是平仓/去杠杆，不能单凭该指标断言方向。")
    else:
        add("- **OI持仓量：** 本轮数据源不可得，缺失项记0分，不把未知当成真实零值。")
    add("- **清算热力图：** 公开REST未提供真实逐档强平热力图，本报告不编造清算簇；仅用前高/前低、插针/清扫和公开OI作代理。")
    above_text = " / ".join(fmt_price(l.price, tick) for l in a.levels_above[:3]) or "暂无"
    below_text = " / ".join(fmt_price(l.price, tick) for l in a.levels_below[:3]) or "暂无"
    add(f"- **潜在流动性池：** 上方关注 {above_text}；下方关注 {below_text}（均由摆动高低点构建，不是热力图）。")
    add("")
    add("### 4.2 结构证据（当前优先观察单）")
    add("")
    ev = best.evidence
    add(f"- **历史转折点/针头：** 支撑/压力聚类权重 {ev.get('level_weight', 0):.2f}，总触及 {ev.get('touches', 0)} 次，"
        f"其中长影线拒绝次数 {ev.get('wick_touches', 0)}。")
    add(f"- **流动性清扫：** 近30根5M相对该单点的清扫/收回强度 {ev.get('sweep_score', 0):.2f}；"
        f"主动买入对齐 {ev.get('cvd_alignment', .5):.2f}，资金费率对齐 {ev.get('funding_alignment', .5):.2f}，"
        f"OI对齐 {ev.get('oi_alignment', .5):.2f}，近60分钟价格变化 {ev.get('price_change_60m_pct', 0):+.2f}%。")
    fvg = ev.get("fvg_zone")
    ob = ev.get("ob_zone")
    fvg_text = "窗口内无未回补的匹配FVG" if not fvg else f"{fvg['tf']} {'看涨' if fvg['direction'] == 'long' else '看跌'} FVG {fmt_price(fvg['low'], tick)}–{fmt_price(fvg['high'], tick)}（距最近K线{fvg['age']}根）"
    ob_text = "窗口内无未失效的匹配订单块" if not ob else f"{ob['tf']} {'需求' if ob['direction'] == 'long' else '供给'}订单块 {fmt_price(ob['low'], tick)}–{fmt_price(ob['high'], tick)}（形成于{ob['age']}根前）"
    add(f"- **ICT OB/FVG：** {fvg_text}；{ob_text}。评分 FVG {ev.get('fvg_score', 0):.2f} / OB {ev.get('ob_score', 0):.2f}（0–1）。")
    add(f"- **道氏/形态：** 摆动结构 {ev.get('dow_signal', 'n/a')}；匹配K线/2B/123形态：{'、'.join(ev.get('patterns', [])) or '无'}。")
    patterns_123 = ev.get("patterns_123", [])
    if patterns_123:
        status_cn = {"confirmed": "已突破P2确认", "forming": "P3形成中，等突破P2确认", "invalid": "已失效", "invalid_after_confirmation": "确认后失效"}
        parts_123 = []
        for p in patterns_123[:6]:
            parts_123.append(
                f"{p['tf']} {p['name']}（{status_cn.get(p['status'], p['status'])}）"
                f" P1={fmt_price(p['p1'], tick)} / P2={fmt_price(p['p2'], tick)} / P3={fmt_price(p['p3'], tick)}，"
                f"触发=P2 {fmt_price(p['trigger'], tick)}，失效=P3 {fmt_price(p['invalid'], tick)}"
                f"，距P3 {p.get('age_bars', 0)} 根K线"
                + ("，P3略破P1属试探" if p.get("trial") else "")
            )
        add("- **123反转结构：** " + "；".join(parts_123) + "。")
    else:
        add("- **123反转结构：** 最近窗口未检测到满足下降/上升趋势→P1→P2回调→P3不破P1的三点结构；该项不给正向加分。")
    add(f"- **量价/MACD：** 方向性成交额对齐 {ev.get('volume_alignment', .5):.2f}；MACD/RSI动能对齐 {ev.get('momentum_alignment', .5):.2f}。")
    add(f"- **指标覆盖：** {a.derivatives_note or a.derivatives_source or '部分资金指标不可得'}。")
    add("")
    add("### 4.3 技术分析百分制权重")
    add("")
    add("| 评分项 | 得分 | 权重 |")
    add("|---|---:|---:|")
    for key, max_points in SCORE_MAX.items():
        add(f"| {key} | {best.score_parts.get(key, 0)}/{max_points} | {max_points}% |")
    add(f"| **合计** | **{a.score_total}/100 · {a.score_status}** | 100% |")
    add("")
    add("> 评分严格按交易者指定的七项权重计分：历史转折点与针头25%、流动性清扫与诱多诱空20%、4H/1H趋势15%、ICT订单块与FVG15%、成交量与MACD动能10%、道氏及K线形态10%、斐波那契5%。它是规则化证据评分，不是历史胜率或收益承诺。")
    add("")
    add("## 五、四单策略参考")
    add("")
    if a.risk_mode == "percent":
        scale_text = "止损基准取该单入场价的0.53%。"
    elif a.risk_mode == "absolute":
        scale_text = "止损基准为12个报价单位（仅适合与ETH价格尺度相近的标的）。"
    else:
        scale_text = "止损基准取该币种5分钟 ATR14，随各自波动率调整。"
    add(f"统一采用**单点确认模式**：每个方案都按**自身入场价**计算止损和止盈。按 **EasiCoin该合约单仓最大杠杆 {a.leverage:.0f}倍**，"
        f"**保证金止损必须落在 {a.min_loss_pct:.0f}%–{a.max_loss_pct:.0f}% 区间**，换算为"
        f"**价格止损幅度 {a.min_price_stop_pct:.2f}%–{a.max_price_stop_pct:.2f}%**"
        f"（{a.min_loss_pct:.0f}%÷{a.leverage:.0f} 至 {a.max_loss_pct:.0f}%÷{a.leverage:.0f}）。"
        "**止盈距离≥止损距离×1.5，盈亏比要求1:1.5以上**。"
        + scale_text
        + f"若波动基准换算的保证金亏损低于{a.min_loss_pct:.0f}%，放宽到该币的{a.min_loss_pct:.0f}%下限；高于{a.max_loss_pct:.0f}%，压缩到该币的{a.max_loss_pct:.0f}%上限。"
        "随后按各自tick取整并校验保证金区间与盈亏比。本报告保留四单观察方案，只有模型评分最高且满足评优条件的一单会成为最终优先观察单。")
    add("")
    for plan in a.plans:
        add(f"### 第{'一' if plan.order_no == 1 else '二' if plan.order_no == 2 else '三' if plan.order_no == 3 else '四'}单｜{a.symbol} {plan.kind}")
        add("")
        add(f"**方向：** {_side_cn(plan.side)}　**模型分：** {plan.score}/100　**类型：** {plan.priority}  ")
        add(f"**参考入场：** **{fmt_price(plan.entry, tick)}**  ")
        adjust_note = ""
        if plan.risk_cap_applied:
            adjust_note = f"，基准风险过大，已按{a.max_loss_pct:.0f}%保证金上限压缩"
        elif plan.risk_floor_applied:
            adjust_note = f"，基准风险过小，已按{a.min_loss_pct:.0f}%保证金下限设置"
        add(f"**预设止损：** {fmt_price(plan.stop, tick)}（价格距离 {fmt_price(plan.stop_distance, tick)}，价格止损幅度 {plan.stop_pct:.2f}%，{a.leverage:.0f}倍杠杆下保证金预计亏损 {plan.stop_pct * a.leverage:.2f}%{adjust_note}）  ")
        add(f"**止盈目标：** {fmt_price(plan.tp1, tick)}（价格距离 {fmt_price(plan.tp1_distance, tick)}，价格收益率 {plan.return1_pct:.2f}%，保证金预计收益率 {plan.return1_pct * a.leverage:.2f}%，盈亏比 1:{plan.rr1:.2f}）")
        position = a.position_for(plan)
        add(f"**仓位管理：** 单次保证金 {position['margin_per_trade_usdt']:,.2f} USDT → 名义仓位 {position['notional_usdt']:,.2f} USDT（约 {position['quantity']:,.6f} {a.base}）；"
            f"止损预计亏损 {position['stop_loss_usdt']:,.2f} USDT（账户 {position['account_loss_pct']:.2f}%）；"
            f"止盈预计盈利 {position['take_profit_usdt']:,.2f} USDT（账户 {position['account_gain_pct']:.2f}%）")
        add("")
        add(f"**入场逻辑：** {plan.thesis}  ")
        add(f"**触发条件：** {plan.trigger}")
        if (plan.side == "long" and plan.entry >= a.price) or (plan.side == "short" and plan.entry <= a.price):
            add("")
            add("> ⚠ 该单点已越过现价，视为错过，不追单。")
        add("")
    add(f"### 四单理论价格与{a.leverage:.0f}倍保证金收益率")
    add("")
    add("| 策略 | 单点入场 | 止损 | 止盈 | 价格止损 | 价格止盈 | 保证金亏损 | 保证金收益 | 盈亏比 |")
    add("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for plan in a.plans:
        side = "多" if plan.side == "long" else "空"
        add(f"| {fmt_price(plan.entry, tick)}{side} | {fmt_price(plan.entry, tick)} | {fmt_price(plan.stop, tick)} | {fmt_price(plan.tp1, tick)} | {plan.stop_pct:.2f}% | {plan.return1_pct:.2f}% | {plan.stop_pct * a.leverage:.2f}% | {plan.return1_pct * a.leverage:.2f}% | 1:{plan.rr1:.2f} |")
    add("")
    add(f"以上保证金盈亏 = 价格变动幅度 × EasiCoin该币最大杠杆 {a.leverage:.0f}倍，**未计手续费、滑点及资金费率**；止盈止损均基于单点参考价，不是成交保证。"
        "高杠杆下交易所的实际强平价可能早于止损价，开仓前必须核对逐仓/全仓、维持保证金与强平引擎。")
    add("")
    add("### 固定本金与单次保证金仓位管理")
    add("")
    add(f"账户本金 **{a.account_equity_usdt:,.2f} USDT**；单次开仓保证金 **{a.margin_per_trade_usdt:,.2f} USDT**（占本金 {a.margin_per_trade_usdt / a.account_equity_usdt * 100:.2f}%）。"
        "**名义仓位 = 保证金 × 该币EasiCoin最大杠杆；数量 ≈ 名义仓位 ÷ 单点入场价。** 四单是备选情景，不是同时下单；不要重复押同一风险。")
    add("")
    add("| 策略 | 杠杆 | 单次保证金USDT | 名义仓位USDT | 数量（币） | 止损亏损USDT | 占账户 | 止盈盈利USDT | 占账户 |")
    add("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for plan in a.plans:
        pos = a.position_for(plan)
        add(f"| {plan.kind} | {a.leverage:.0f}倍 | {pos['margin_per_trade_usdt']:,.2f} | {pos['notional_usdt']:,.2f} | {pos['quantity']:,.6f} | "
            f"{pos['stop_loss_usdt']:,.2f} | {pos['account_loss_pct']:.2f}% | {pos['take_profit_usdt']:,.2f} | {pos['account_gain_pct']:.2f}% |")
    add("")
    add("## 六、行情走势推演图")
    add("")
    add(a.scenario)
    add("")
    add("> 图中为条件化情景推演，不使用未来K线；未触发确认则放弃，不提前预判突破。")
    add("")
    add("## 七、TradingAgents 风格多角色决策")
    add("")
    add("| 分析角色 | 当前规则化观点 |")
    add("|---|---|")
    for role, view in a.role_table:
        add(f"| {role} | {_md_cell(view)} |")
    add("")
    add("> 说明：以上角色是本地规则生成的多视角摘要，便于按固定模板阅读；并未调用 TradingAgents 官方框架或外部大模型。")
    add("")
    add("## 八、雷达主观察方案（自定义风控；非天赐V2执行单）")
    add("")
    add(f"### {'等待确认' if best.gate_passed else '硬否决·仅供复盘，不推送'}｜{a.symbol} {fmt_price(best.entry, tick)} {best.kind}")
    add("")
    add("| 项目 | 数值 |")
    add("|---|---:|")
    add(f"| 方向 | {_side_cn(best.side)} |")
    add(f"| 使用杠杆 | EasiCoin该币单仓最大 {a.leverage:.0f}倍 |")
    add(f"| 账户本金 | {a.account_equity_usdt:,.2f} USDT |")
    add(f"| 单次开仓保证金 | {a.margin_per_trade_usdt:,.2f} USDT（本金的 {a.margin_per_trade_usdt / a.account_equity_usdt * 100:.2f}%） |")
    add(f"| 名义仓位 | {a.notional_per_trade_usdt:,.2f} USDT（约 {a.notional_per_trade_usdt / best.entry:,.6f} {a.base}） |")
    add(f"| 参考入场 | {fmt_price(best.entry, tick)} |")
    add(f"| 预设止损 | {fmt_price(best.stop, tick)} |")
    add(f"| 止盈目标 | {fmt_price(best.tp1, tick)} |")
    add(f"| 价格止损幅度 | {best.stop_pct:.2f}%（允许 {a.min_price_stop_pct:.2f}%–{a.max_price_stop_pct:.2f}%） |")
    add(f"| 保证金预计亏损 | {best.stop_pct * a.leverage:.2f}%（要求 {a.min_loss_pct:.0f}%–{a.max_loss_pct:.0f}%） |")
    add(f"| 保证金预计收益 | {best.return1_pct * a.leverage:.2f}% |")
    pos = a.position_for(best)
    add(f"| 止损预计亏损 | {pos['stop_loss_usdt']:,.2f} USDT（账户 -{pos['account_loss_pct']:.2f}%） |")
    add(f"| 止盈预计盈利 | {pos['take_profit_usdt']:,.2f} USDT（账户 +{pos['account_gain_pct']:.2f}%） |")
    add(f"| 盈亏比 | 1:{best.rr1:.2f}（要求≥1:1.50） |")
    add(f"| 模型评分 | {a.score_total}/100 · {a.score_status} |")
    add(f"| 单点性质 | {best.priority} |")
    add(f"| 4H方向闸门 | {'通过' if best.gate_passed else '硬否决：' + '；'.join(best.gate_reasons)} |")
    add(f"| V2硬时序 | 阶段{best.sequence_stage}：{best.sequence_msg or '未评估'} |")
    add(f"| 目标前结构空间 | {'通过：TP1前无同向阻挡' if best.structural_target_ok else '硬否决：TP1前存在反向结构位'} |")
    add(f"| 入场距现价 | {best.entry_distance_r:.2f}R（要求≥0.25R） |")
    if getattr(a, "aicoin", None):
        add(f"| AiCoin清算证据 | {_md_cell(selected_summary(a.aicoin))} |")
    add("")
    if best.gate_passed:
        add("#### 入场条件")
        add("")
        for item in _trigger_bullets(best, tick):
            add(f"- {item}")
        add("")
        add(f"**失效条件：** {a.invalidation_text} 硬止损仍为 {fmt_price(best.stop, tick)}；触发逻辑失效时不等待硬止损。")
        add("")
        verb = "追空" if best.side == "short" else "追多"
        add(f"**最终判断：** 现在 **{fmt_price(a.price, tick)}** 先观望，等待 **{fmt_price(best.entry, tick)} {best.kind}** 的确认信号，"
            f"比在中间位置直接{verb}更符合按币种杠杆制定的风控。未到单点、未确认、保证金止损不在区间或盈亏比不足1:1.5，均视为机会无效。")
    else:
        add("#### 硬否决说明")
        add("")
        for reason in best.gate_reasons:
            add(f"- {reason}")
        add("")
        add("**最终判断：** 本轮雷达没有通过4H顺势闸门的有效候选，输出观望；上方表格只是最高原始分候选的复盘记录，不是建议入场，不进入Telegram观察单推送。")
    add("")
    add("---")
    add("")
    add("## 附：全市场模型评分榜（前10）")
    add("")
    add("| 排名 | 合约 | 现价 | 模型最优方案 | 单点入场 | 评分 | 状态 |")
    add("|---:|---|---:|---|---:|---:|---|")
    for i, item in enumerate(leaderboard[:10], start=1):
        w = item.watch
        if w is None:
            continue
        add(f"| {i} | {item.symbol} | {fmt_price(item.price, item.tick_size)} | {w.kind} | {fmt_price(w.entry, item.tick_size)} | {item.score_total} | {item.score_status} |")
    add("")
    if meta.get("errors"):
        add(f"> 数据窗口内 {len(meta['errors'])} 个合约请求失败，未纳入排名；详情见 latest.json。")
        add("")
    add("**风险声明：** 本文由公开行情自动生成，仅作行情研究推演与复盘训练，不构成投资建议、交易指令或收益承诺。"
        "数字资产波动剧烈，模型可能出错；历史技术指标不代表未来表现。")
    add("")
    return "\n".join(lines)


def best_order_message(a: SymbolAnalysis, meta: dict[str, Any], heading: str = "加密雷达自定义模型最高分观察（非V2执行单）") -> str:
    p = a.watch
    if p is None:
        return "本轮无有效候选单，输出观望。"
    tick = a.tick_size
    step = a.order_step or tick
    v2 = meta.get("tianci_v2") or {}
    v2_prefix = ""
    if v2.get("global"):
        v2_prefix = f"【天赐V2独立复核】{v2['global'].get('conclusion', '')}\n\n"
    invalidation = f"15分钟收盘{'站上' if p.side == 'short' else '跌破'} {fmt_price(p.invalidation_price, step)} 则逻辑失效，取消该方案，不立即反手。"
    return (
        v2_prefix + f"【{heading}｜仅研究，不构成交易建议】\n"
        + f"{a.symbol} · {p.kind} · {_side_cn(p.side)}\n"
        f"现价 {fmt_price(a.price, tick)}；模型分 {a.score_total}/100（{a.score_status}）\n"
        f"单点入场 {fmt_price(p.entry, step)}｜止损 {fmt_price(p.stop, step)}（价格-{p.stop_pct:.2f}%）｜止盈 {fmt_price(p.tp1, step)}（价格+{p.return1_pct:.2f}%）\n"
        f"EasiCoin该币单仓最大杠杆 {a.leverage:.0f}倍：止损对应保证金约-{p.stop_pct * a.leverage:.2f}%，止盈约+{p.return1_pct * a.leverage:.2f}%\n"
        f"保证金止损区间 {a.min_loss_pct:.0f}%–{a.max_loss_pct:.0f}%（价格止损{a.min_price_stop_pct:.2f}%–{a.max_price_stop_pct:.2f}%）；"
        f"盈亏比 1:{p.rr1:.2f}（要求≥1:1.50）；未计手续费、资金费率和滑点\n"
        f"仓位：本金 {a.account_equity_usdt:,.0f} USDT｜单次保证金 {a.margin_per_trade_usdt:,.0f} USDT｜{a.leverage:.0f}倍名义仓位 {a.notional_per_trade_usdt:,.2f} USDT（约 {a.notional_per_trade_usdt / p.entry:,.6f} {a.base}）\n"
        f"止损预计亏损 {a.position_for(p)['stop_loss_usdt']:,.2f} USDT（账户 -{a.position_for(p)['account_loss_pct']:.2f}%）；止盈预计盈利 {a.position_for(p)['take_profit_usdt']:,.2f} USDT（账户 +{a.position_for(p)['account_gain_pct']:.2f}%）\n"
        f"触发条件：{p.trigger}\n"
        f"失效条件：{invalidation}\n"
        + (f"AiCoin清算：{selected_summary(a.aicoin)}\n" if getattr(a, "aicoin", None) else "")
        + f"当前操作：观望等待确认。数据时间：{meta.get('now_cst', '')}"
    )


def render_console_leaderboard(ranked: list[SymbolAnalysis], n: int = 10) -> str:
    lines = ["排名  合约            评分  最优方案            单点入场        "]
    for i, a in enumerate(ranked[:n], start=1):
        p = a.watch
        if not p:
            continue
        lines.append(f"{i:>3}   {a.symbol:<14} {a.score_total:>4}  {p.kind:<15} {fmt_price(p.entry, a.tick_size):>12}")
    return "\n".join(lines)
