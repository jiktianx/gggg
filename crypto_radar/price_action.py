"""Naked-K / price-action evidence layer for the staged radar-lab build.

This is observational research evidence only. It does not change the custom
score, the risk gates or the Telegram message template. Every signal is
computed from closed candles; no future bar is used.
"""
from __future__ import annotations

import math
from typing import Any

from .models import Candle, TimeframeState


def classify_bar(candle: Candle, previous: Candle | None = None, atr: float = 0.0) -> dict[str, Any]:
    """Describe one closed candle as trend/rejection/inside/outside evidence."""
    o, h, l, c = candle.open, candle.high, candle.low, candle.close
    rng = max(h - l, 1e-12)
    body = abs(c - o)
    upper = h - max(o, c)
    lower = min(o, c) - l
    close_pos = (c - l) / rng
    body_ratio = body / rng
    d = 1 if c > o else -1 if c < o else 0
    tags: list[str] = []
    if body_ratio >= 0.65 and ((d == 1 and close_pos >= 0.7) or (d == -1 and close_pos <= 0.3)):
        tags.append("强趋势K")
    if body <= 0.35 * rng:
        tags.append("十字/小实体")
    if lower >= max(1.5 * max(body, rng * 0.12), atr * 0.25) and close_pos >= 0.6:
        tags.append("看涨拒绝K（长下影）")
    if upper >= max(1.5 * max(body, rng * 0.12), atr * 0.25) and close_pos <= 0.4:
        tags.append("看跌拒绝K（长上影）")
    if previous is not None:
        if h <= previous.high and l >= previous.low:
            tags.append("内包K")
        if h >= previous.high and l <= previous.low:
            tags.append("外包K")
        if d == 1 and previous.close < previous.open and c >= previous.open and o <= previous.close:
            tags.append("看涨吞没")
        if d == -1 and previous.close > previous.open and c <= previous.open and o >= previous.close:
            tags.append("看跌吞没")
    return {"direction": "bull" if d > 0 else "bear" if d < 0 else "flat",
            "body_ratio": round(body_ratio, 3), "close_position": round(close_pos, 3),
            "upper_wick_ratio": round(upper / rng, 3), "lower_wick_ratio": round(lower / rng, 3),
            "tags": tags}


def _pullback_info(state: TimeframeState) -> dict[str, Any]:
    hs, ls = state.swing_highs, state.swing_lows
    if state.bias >= 0.15 and hs:
        last_high = hs[-1]
        after = [x for x in ls if x.index > last_high.index]
        depth = (last_high.price - min((state.bars[-1].low, *(x.price for x in after)))) / max(last_high.price, 1e-12)
        return {"label": f"H{min(len(after), 4)}" if after else "H0（无回调低点）", "type": "bull_pullback",
                "completed_pivots": len(after), "depth_pct": round(depth * 100, 3)}
    if state.bias <= -0.15 and ls:
        last_low = ls[-1]
        after = [x for x in hs if x.index > last_low.index]
        depth = (max((state.bars[-1].high, *(x.price for x in after))) - last_low.price) / max(last_low.price, 1e-12)
        return {"label": f"L{min(len(after), 4)}" if after else "L0（无反弹高点）", "type": "bear_pullback",
                "completed_pivots": len(after), "depth_pct": round(depth * 100, 3)}
    return {"label": "区间无清晰H/L序列", "type": "range", "completed_pivots": 0, "depth_pct": 0.0}


def analyze_timeframe_price_action(state: TimeframeState) -> dict[str, Any]:
    bars = state.bars
    latest = bars[-1]
    previous = bars[-2] if len(bars) >= 2 else None
    bar = classify_bar(latest, previous, state.atr)
    lookback = bars[:-1][-20:]
    prior_high = max(x.high for x in lookback)
    prior_low = min(x.low for x in lookback)
    if latest.high > prior_high and latest.close < prior_high:
        breakout = "向上假突破/扫高回落"
    elif latest.low < prior_low and latest.close > prior_low:
        breakout = "向下假突破/扫低收回"
    elif latest.close > prior_high:
        breakout = "收盘上破近20根高点（需回测）"
    elif latest.close < prior_low:
        breakout = "收盘下破近20根低点（需回测）"
    else:
        breakout = "近20根区间内"
    direction = 1 if state.bias > 0 else -1 if state.bias < 0 else 0
    strong_follow = bool(direction and ((latest.close > previous.close) if direction > 0 else (latest.close < previous.close)))
    trend_bars = sum(1 for b in bars[-10:] if (b.close > b.open if direction > 0 else b.close < b.open))
    momentum_quality = max(0.0, min(1.0, (state.bias * direction + 1) / 2.0)) if direction else 0.5
    return {
        "tf": state.tf, "close": state.close, "atr": round(state.atr, 8),
        "bias": round(state.bias, 3), "regime": state.label,
        "latest_closed_candle": bar, "pullback": _pullback_info(state),
        "breakout_state": breakout, "last10_trend_bar_fraction": round(trend_bars / 10.0, 2),
        "follow_through": strong_follow, "momentum_quality": round(momentum_quality, 3),
        "note": "Hn/Ln为已确认波段后的第n个次级别回调枢轴近似；只是背景证据，不单独触发交易。",
    }


def analyze_price_action(states: dict[str, TimeframeState]) -> dict[str, Any]:
    out = {tf: analyze_timeframe_price_action(states[tf]) for tf in ("4h", "1h", "15m", "5m")}
    # A simple context label, not a trade signal and not fed into the score yet.
    big, small = states["4h"], states["15m"]
    aligned = big.bias * small.bias > 0 and abs(big.bias) >= 0.38
    conflict = big.bias * small.bias < 0
    context = "4H趋势与15M同向" if aligned else "大周期偏强/小周期逆向（等待回调结束）" if big.bias * small.bias < 0 else "区间/方向不明确"
    if conflict and abs(big.bias) < 0.38:
        context = "4H强度不足且15M逆向，不追单"
    return {"model": "裸K价格行为观察层（研究）", "context": context,
            "timeframes": out, "affects_score_or_push": False}
