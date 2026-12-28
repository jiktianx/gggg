from __future__ import annotations

import math
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING, ROUND_HALF_UP
from statistics import mean
from typing import Any

from .indicators import atr, clamp, ema, macd, mean as avg, rsi
from .models import Candle, Level, Plan, SwingPoint, SymbolAnalysis, TimeframeState
from .v2 import radar_sequence_stage
from .price_action import analyze_price_action


TFS = ["4h", "1h", "15m", "5m"]
TF_LABELS = {"4h": "4小时", "1h": "1小时", "15m": "15分钟", "5m": "5分钟"}
TF_LEVEL_WEIGHT = {"4h": 3.0, "1h": 2.2, "15m": 1.5, "5m": 0.8}
SWING_K = {"4h": 2, "1h": 2, "15m": 2, "5m": 2}


def _sign(x: float) -> int:
    return 1 if x > 0 else -1 if x < 0 else 0


def detect_pivots(bars: list[Candle], k: int = 2) -> tuple[list[SwingPoint], list[SwingPoint]]:
    highs: list[SwingPoint] = []
    lows: list[SwingPoint] = []
    n = len(bars)
    if n < 2 * k + 1:
        return highs, lows
    for i in range(k, n - k):
        window_h = [bars[j].high for j in range(i - k, i + k + 1)]
        window_l = [bars[j].low for j in range(i - k, i + k + 1)]
        if bars[i].high == max(window_h) and bars[i].high > bars[i - 1].high:
            highs.append(SwingPoint(i, bars[i].high, bars[i].open_time, "high"))
        if bars[i].low == min(window_l) and bars[i].low < bars[i - 1].low:
            lows.append(SwingPoint(i, bars[i].low, bars[i].open_time, "low"))
    return highs, lows


def _structure_text(state: TimeframeState, closes: list[float], ema20: list[float], ema50: list[float], range_pos: float) -> str:
    if len(state.swing_highs) >= 2 and len(state.swing_lows) >= 2:
        hh = state.swing_highs[-1].price > state.swing_highs[-2].price
        hl = state.swing_lows[-1].price > state.swing_lows[-2].price
        if hh and hl:
            swing = "高低点同步抬升"
        elif (not hh) and (not hl):
            swing = "高低点持续下移"
        elif hh and not hl:
            swing = "高点抬高、低点下移"
        else:
            swing = "高点降低、低点抬高"
    else:
        swing = "波动结构尚不完整"
    close = closes[-1]
    if close > ema20[-1] and close > ema50[-1]:
        ma = "站上EMA20与EMA50"
    elif close < ema20[-1] and close < ema50[-1]:
        ma = "位于EMA20与EMA50下方"
    elif ema20[-1] > ema50[-1]:
        ma = "EMA20在EMA50上方但价格整理"
    else:
        ma = "EMA20在EMA50下方但价格反抽"
    return f"{swing}，{ma}，处于近期波动区间{'上沿' if range_pos >= 0.65 else '下沿' if range_pos <= 0.35 else '中部'}"


def analyze_timeframe(tf: str, bars: list[Candle]) -> TimeframeState:
    if len(bars) < 55:
        raise ValueError(f"{tf}: need at least 55 closed bars, got {len(bars)}")
    closes = [b.close for b in bars]
    highs = [b.high for b in bars]
    lows = [b.low for b in bars]
    volumes = [b.volume for b in bars]
    quote_volumes = [b.quote_volume for b in bars]

    ema20s = ema(closes, 20)
    ema50s = ema(closes, 50)
    rsis = rsi(closes, 14)
    dif, dea, hist = macd(closes, 12, 26, 9)
    atrs = atr(highs, lows, closes, 14)
    atr_now = max(atrs[-1], closes[-1] * 1e-7, 1e-12)
    swing_highs, swing_lows = detect_pivots(bars, SWING_K[tf])
    n_range = 24 if tf in ("15m", "5m") else 20
    rng_high = max(highs[-n_range:])
    rng_low = min(lows[-n_range:])
    rng_pos = (closes[-1] - rng_low) / max(rng_high - rng_low, 1e-12)

    # Continuous trend bias in [-1, 1]. It combines location versus EMAs,
    # EMA alignment/slope, MACD histogram and the latest swing sequence.
    c1 = math.tanh((closes[-1] - ema50s[-1]) / (1.25 * atr_now))
    c2 = math.tanh((ema20s[-1] - ema50s[-1]) / (0.95 * atr_now))
    c3 = math.tanh((ema20s[-1] - ema20s[-5]) / (1.05 * atr_now))
    c4 = math.tanh(hist[-1] / (0.33 * atr_now))
    if len(swing_highs) >= 2 and len(swing_lows) >= 2:
        hs = math.tanh((swing_highs[-1].price - swing_highs[-2].price) / (0.9 * atr_now))
        ls = math.tanh((swing_lows[-1].price - swing_lows[-2].price) / (0.9 * atr_now))
        c5 = clamp((hs + ls) / 2.0)
    else:
        h_recent = max(highs[-12:-4])
        h_prev = max(highs[-24:-12]) if len(highs) >= 24 else max(highs[:12])
        l_recent = min(lows[-12:-4])
        l_prev = min(lows[-24:-12]) if len(lows) >= 24 else min(lows[:12])
        c5 = clamp((math.tanh((h_recent - h_prev) / (1.0 * atr_now)) + math.tanh((l_recent - l_prev) / (1.0 * atr_now))) / 2.0)
    bias = clamp((1.05 * c1 + 1.15 * c2 + 1.15 * c3 + 0.95 * c4 + 1.15 * c5) / 5.45)

    qsum = sum(quote_volumes[-20:]) or 1e-12
    signed_volume = sum(q * (1 if b.close > b.open else -1 if b.close < b.open else 0) for b, q in zip(bars[-20:], quote_volumes[-20:])) / qsum
    buy_q = sum(b.taker_buy_quote for b in bars[-20:])
    taker_imbalance = clamp(2.0 * buy_q / qsum - 1.0)
    cvd_proxy = sum((2.0 * b.taker_buy_quote - b.quote_volume) for b in bars[-20:]) / qsum
    vol_ratio = avg(volumes[-3:]) / max(avg(volumes[-23:-3]), 1e-12)

    state = TimeframeState(
        tf=tf,
        bars=bars,
        bias=bias,
        label="",  # filled below using cross-timeframe context
        ema20=ema20s[-1],
        ema50=ema50s[-1],
        ema_slope=(ema20s[-1] - ema20s[-5]),
        macd=dif[-1],
        macd_signal=dea[-1],
        macd_hist=hist[-1],
        macd_hist_slope=hist[-1] - hist[-3],
        rsi=rsis[-1],
        atr=atr_now,
        close=closes[-1],
        range_high=rng_high,
        range_low=rng_low,
        range_pos=clamp(rng_pos, 0.0, 1.0),
        volume_ratio=vol_ratio,
        signed_volume=signed_volume,
        taker_imbalance=taker_imbalance,
        cvd_proxy=cvd_proxy,
        structure_text="",
        swing_highs=swing_highs,
        swing_lows=swing_lows,
    )
    state.structure_text = _structure_text(state, closes, ema20s, ema50s, rng_pos)
    return state


def _base_regime(bias: float) -> str:
    if bias >= 0.38:
        return "上涨趋势"
    if bias >= 0.15:
        return "震荡偏多"
    if bias <= -0.38:
        return "下跌趋势"
    if bias <= -0.15:
        return "震荡偏空"
    return "震荡"


def label_timeframes(states: dict[str, TimeframeState]) -> None:
    s4, s1, s15, s5 = (states[x] for x in TFS)
    s4.label = _base_regime(s4.bias)
    if s4.bias <= -0.20:
        if s1.bias <= -0.32:
            s1.label = "下跌延续"
        elif s1.rsi <= 42 or s1.bias > -0.10:
            s1.label = "超跌反弹"
        elif s1.bias < 0:
            s1.label = "低位震荡"
        else:
            s1.label = "反弹修复"
    elif s4.bias >= 0.20:
        if s1.bias >= 0.32:
            s1.label = "上涨延续"
        elif s1.rsi >= 58 or s1.bias < 0.10:
            s1.label = "高位回踩"
        elif s1.bias > 0:
            s1.label = "高位震荡"
        else:
            s1.label = "回调修复"
    else:
        s1.label = _base_regime(s1.bias)

    if s15.bias >= 0.38:
        s15.label = "上涨趋势"
    elif s15.bias <= -0.38:
        s15.label = "下跌趋势"
    elif s15.range_pos >= 0.66:
        s15.label = "高位震荡"
    elif s15.range_pos <= 0.34:
        s15.label = "低位震荡"
    else:
        s15.label = "区间震荡"

    if s4.bias <= -0.20 and s5.bias > 0.08:
        s5.label = "短线反弹"
    elif s4.bias >= 0.20 and s5.bias < -0.08:
        s5.label = "短线回调"
    elif s5.bias >= 0.38:
        s5.label = "短线走强"
    elif s5.bias <= -0.38:
        s5.label = "短线走弱"
    else:
        s5.label = "短线震荡"


def build_levels(states: dict[str, TimeframeState], price: float, atr5: float) -> tuple[list[Level], list[Level], list[Level]]:
    raw: list[tuple[float, float, str, str]] = []
    for tf in TFS:
        st = states[tf]
        for sp in st.swing_highs:
            raw.append((sp.price, TF_LEVEL_WEIGHT[tf], f"{TF_LABELS[tf]}前高", "high"))
        for sp in st.swing_lows:
            raw.append((sp.price, TF_LEVEL_WEIGHT[tf], f"{TF_LABELS[tf]}前低", "low"))
    if not raw:
        return [], [], []
    raw.sort(key=lambda x: x[0])
    tol = max(price * 0.0011, atr5 * 0.20, 1e-10)
    clusters: list[dict[str, Any]] = []
    for p, w, source, kind in raw:
        if not clusters:
            clusters.append({"prices": [(p, w)], "hs": [], "ls": []})
            if kind == "high":
                clusters[-1]["hs"].append(source)
            else:
                clusters[-1]["ls"].append(source)
            continue
        cluster = clusters[-1]
        center = sum(px * ww for px, ww in cluster["prices"]) / sum(ww for _, ww in cluster["prices"])
        if abs(p - center) <= tol:
            cluster["prices"].append((p, w))
            if kind == "high" and source not in cluster["hs"]:
                cluster["hs"].append(source)
            if kind == "low" and source not in cluster["ls"]:
                cluster["ls"].append(source)
        else:
            clusters.append({"prices": [(p, w)], "hs": [source] if kind == "high" else [], "ls": [source] if kind == "low" else []})
    result: list[Level] = []
    for c in clusters:
        wsum = sum(ww for _, ww in c["prices"])
        avg_price = sum(px * ww for px, ww in c["prices"]) / wsum
        # Each distinct timeframe source is counted once. Repeated touches
        # from the same timeframe still increase the touch count.
        weight = 0.0
        for src in set(c["hs"] + c["ls"]):
            for tf in TFS:
                if src.startswith(TF_LABELS[tf]):
                    weight += TF_LEVEL_WEIGHT[tf]
        result.append(
            Level(
                price=avg_price,
                side="above" if avg_price > price else "below",
                weight=weight,
                touches=len(c["prices"]),
                high_sources=c["hs"],
                low_sources=c["ls"],
            )
        )
    above = sorted([l for l in result if l.price > price], key=lambda x: x.price)
    below = sorted([l for l in result if l.price < price], key=lambda x: x.price, reverse=True)
    return result, above, below


def _actionable_levels(above: list[Level], below: list[Level], price: float, atr5: float, tick: float) -> tuple[Level, Level, Level, Level]:
    min_dist = max(atr5 * 0.22, tick * 2)
    a = [l for l in above if l.price - price >= min_dist]
    b = [l for l in below if price - l.price >= min_dist]

    def synthetic(side: str, offset: float) -> Level:
        p = price + offset if side == "above" else price - offset
        return Level(price=p, side=side, weight=0.0, touches=0, high_sources=[], low_sources=[])

    if len(a) >= 1:
        r1 = a[0]
    else:
        r1 = synthetic("above", max(atr5 * 0.8, tick * 3))
    r2 = next((l for l in a if l.price - r1.price >= max(atr5 * 0.45, tick * 3)), None)
    if r2 is None:
        r2 = synthetic("above", (r1.price - price) + max(atr5 * 1.1, tick * 4))
    if len(b) >= 1:
        s1 = b[0]
    else:
        s1 = synthetic("below", max(atr5 * 0.8, tick * 3))
    s2 = next((l for l in b if s1.price - l.price >= max(atr5 * 0.45, tick * 3)), None)
    if s2 is None:
        s2 = synthetic("below", (price - s1.price) + max(atr5 * 1.1, tick * 4))
    return r1, r2, s1, s2


def find_fib_legs(states: dict[str, TimeframeState]) -> dict[str, dict[str, Any] | None]:
    st = states["5m"]
    bars = st.bars
    atr5 = st.atr
    max_age = min(len(bars) - 1, 70)
    start_idx = max(2, len(bars) - max_age)
    highs = st.swing_highs
    lows = st.swing_lows
    downs: list[tuple[int, int, float, float]] = []
    ups: list[tuple[int, int, float, float]] = []
    for h in highs:
        if h.index < start_idx:
            continue
        for l in lows:
            if l.index <= h.index or l.index < start_idx:
                continue
            if h.price - l.price >= max(1.3 * atr5, 0.003 * st.close):
                downs.append((h.index, l.index, h.price, l.price))
    for l in lows:
        if l.index < start_idx:
            continue
        for h in highs:
            if h.index <= l.index or h.index < start_idx:
                continue
            if h.price - l.price >= max(1.3 * atr5, 0.003 * st.close):
                ups.append((l.index, h.index, h.price, l.price))
    out: dict[str, dict[str, Any] | None] = {"down": None, "up": None}
    for key, candidates in (("down", downs), ("up", ups)):
        if not candidates:
            continue
        # Prefer the most meaningful impulse leg, using amplitude first and
        # recency as the tie-breaker. A small final wiggle should not replace
        # the main swing that produced the current move.
        first, second, high, low = max(candidates, key=lambda x: (x[2] - x[3], x[1]))
        levels = {}
        for ratio in (0.382, 0.5, 0.618, 0.786, 1.0):
            if key == "down":
                p = low + (high - low) * ratio
            else:
                p = high - (high - low) * ratio
            levels[ratio] = p
        out[key] = {
            "direction": key,
            "high": high,
            "low": low,
            "start_index": first,
            "end_index": second,
            "start_time": bars[first].open_time,
            "end_time": bars[second].open_time,
            "levels": levels,
        }
    return out


def round_to_tick(value: float, tick: float, mode: str = "nearest") -> float:
    if tick <= 0:
        return value
    d = Decimal(str(value))
    t = Decimal(str(tick))
    if mode == "down":
        q = (d / t).to_integral_value(rounding=ROUND_FLOOR)
    elif mode == "up":
        q = (d / t).to_integral_value(rounding=ROUND_CEILING)
    else:
        q = (d / t).to_integral_value(rounding=ROUND_HALF_UP)
    return float(q * t)


def price_decimals(tick: float) -> int:
    if tick <= 0:
        return 6
    s = format(tick, ".12f").rstrip("0").rstrip(".")
    return len(s.split(".")[1]) if "." in s else 0


def fmt_price(value: float, tick: float) -> str:
    dec = min(price_decimals(tick), 10)
    return f"{value:.{dec}f}"


def _level_label(level: Level, fallback: str) -> str:
    if level.sources:
        return "、".join(level.sources[:3])
    return fallback


def order_price_step(base: str, tick: float) -> float:
    """Whole-USDT limit grid for BTC/ETH; keep the exchange tick for alts."""
    if base.upper() in {"BTC", "ETH"} and 0 < tick < 1.0:
        return 1.0
    return tick


def _build_plans(
    states: dict[str, TimeframeState],
    price: float,
    tick: float,
    r1: Level,
    r2: Level,
    s1: Level,
    s2: Level,
    fibs: dict[str, dict[str, Any] | None],
    funding_rate: float,
    risk_mode: str = "atr",
    min_price_stop_pct: float = 0.6,
    max_price_stop_pct: float = 1.0,
    flow_context: dict[str, Any] | None = None,
    order_step: float | None = None,
) -> list[Plan]:
    atr5 = states["5m"].atr
    step = float(order_step) if order_step and order_step > 0 else tick
    if risk_mode == "percent":
        # The supplied ETH review used 12 quote points at ~2260, about 0.53%.
        base_stop_distance = max(price * 0.0053, tick * 3)
    elif risk_mode == "absolute":
        # Literal price points. Only meaningful when the asset's price scale
        # matches the user's instrument (for example an ETH review).
        base_stop_distance = max(12.0, tick * 3)
    else:
        base_stop_distance = max(atr5, tick * 3)
    if base_stop_distance <= 0:
        base_stop_distance = tick * 3
    htf = states["4h"]
    specs = [
        (1, "回踩确认多", "long", s1, "近端支撑"),
        (2, "深度回调多", "long", s2, "深度支撑"),
        (3, "反弹受阻空", "short", r1, "近端压力"),
        (4, "高位诱多空", "short", r2, "高位压力"),
    ]
    plans: list[Plan] = []
    for order_no, kind, side, raw_level, fallback in specs:
        sign = 1 if side == "long" else -1
        if step > tick:
            # BTC/ETH use a whole-USDT limit grid: keep supports below and
            # resistances above by rounding directionally to the order step.
            rounded_level = round_to_tick(raw_level.price, step, "down" if side == "long" else "up")
        else:
            rounded_level = round_to_tick(raw_level.price, tick)
        level = Level(
            price=rounded_level,
            side=raw_level.side,
            weight=raw_level.weight,
            touches=raw_level.touches,
            high_sources=list(raw_level.high_sources),
            low_sources=list(raw_level.low_sources),
        )
        entry = level.price
        # Convert the EasiCoin margin-loss band (120%-200% by default) to a
        # price distance using THIS symbol's own EasiCoin maximum leverage.
        # Then clamp the ATR stop into that band and work in whole order
        # steps (exchange ticks for altcoins, 1 USDT for BTC/ETH). Even step
        # counts give an exact 1.5 reward/risk (2n -> 3n steps).
        step_d = Decimal(str(step))
        entry_d = Decimal(str(entry))
        raw_ticks = max(1, int((Decimal(str(base_stop_distance)) / step_d).to_integral_value(rounding=ROUND_FLOOR)))
        low_amount = entry_d * Decimal(str(min_price_stop_pct)) / Decimal(100)
        high_amount = entry_d * Decimal(str(max_price_stop_pct)) / Decimal(100)
        low_ticks = int((low_amount / step_d).to_integral_value(rounding=ROUND_CEILING))
        high_ticks = int((high_amount / step_d).to_integral_value(rounding=ROUND_FLOOR))
        high_ticks = max(1, high_ticks)
        if low_ticks > high_ticks:
            # This can only happen when the tick size itself is wider than the
            # allowed band. Keep the safest in-band-or-tighter choice.
            low_ticks = high_ticks
        risk_floor_applied = raw_ticks < low_ticks
        risk_cap_applied = raw_ticks > high_ticks
        desired_ticks = min(max(raw_ticks, low_ticks), high_ticks)
        low_even = low_ticks + (low_ticks % 2)
        high_even = high_ticks - (high_ticks % 2)
        if low_even <= high_even:
            candidate = int(round(desired_ticks / 2.0)) * 2
            risk_ticks = min(max(candidate, low_even), high_even)
            reward_ticks = (risk_ticks // 2) * 3
        else:
            # Extremely coarse tick: use the in-band tick count and round the
            # reward UP so the reward/risk is never below 1.5.
            risk_ticks = desired_ticks
            reward_ticks = math.ceil(risk_ticks * 1.5)
        stop_distance = float(Decimal(risk_ticks) * step_d)
        tp1_distance = float(Decimal(reward_ticks) * step_d)
        if side == "long":
            stop = round_to_tick(entry - stop_distance, step)
            tp1 = round_to_tick(entry + tp1_distance, step)
        else:
            stop = round_to_tick(entry + stop_distance, step)
            tp1 = round_to_tick(entry - tp1_distance, step)
        actual_risk = abs(entry - stop) or stop_distance
        actual_tp1 = abs(tp1 - entry)
        rr1 = actual_tp1 / actual_risk
        ret1 = actual_tp1 / entry * 100.0
        source_text = _level_label(level, fallback + "（ATR投影）")
        invalidation_price = round_to_tick(entry - sign * stop_distance * 0.5, step)
        if kind == "回踩确认多":
            trigger = (
                f"先下探 {fmt_price(level.price, step)} 下方清扫流动性，随后 15 分钟重新收复 "
                f"{fmt_price(level.price, step)}，并出现止跌反转结构（长下影/看涨吞没＋放量），回踩不破才考虑。"
            )
            thesis = f"{source_text}形成的近端支撑，回踩确认后看技术性反弹。"
        elif kind == "深度回调多":
            trigger = (
                f"深度回调至 {fmt_price(level.price, step)} 附近，15 分钟出现明显承接"
                f"（放量长下影/阳线吞没），且 MACD 底背离或金叉，二次回踩不破才考虑。"
            )
            thesis = f"{source_text}形成的深度支撑，叠加低点流动性清扫后的修复预期。"
        elif kind == "反弹受阻空":
            trigger = (
                f"反弹至 {fmt_price(level.price, step)} 附近出现假突破或长上影，5 分钟结构转空，"
                f"反抽受阻且无法重新站稳 {fmt_price(level.price, step)} 才考虑。"
            )
            thesis = f"{source_text}形成的近端压力，叠加反弹动能衰减预期。"
        else:
            trigger = (
                f"先向上清扫 {fmt_price(level.price, step)} 附近前高流动性，随后快速跌回 "
                f"{fmt_price(level.price, step)}，形成 2B 假突破，15 分钟二次反抽受阻才考虑。"
            )
            thesis = f"{source_text}形成的高位压力，叠加前高流动性清扫后的诱多反转预期。"
        direction_score = sign * htf.bias
        countertrend = direction_score < 0
        ema_aligned = (htf.close > htf.ema20 > htf.ema50) if sign > 0 else (htf.close < htf.ema20 < htf.ema50)
        trend_aligned = direction_score >= 0.38 and ema_aligned
        if countertrend:
            priority = "逆4小时趋势，硬否决（仅保留为复盘候选）"
        elif not trend_aligned:
            priority = "4H趋势强度不足或均线未同向，硬否决（不推送）"
        else:
            priority = "顺4小时趋势，优先跟踪"
        plan = Plan(
            order_no=order_no,
            kind=kind,
            side=side,
            entry=entry,
            stop=stop,
            tp1=tp1,
            stop_distance=actual_risk,
            tp1_distance=actual_tp1,
            rr1=rr1,
            return1_pct=ret1,
            trigger=trigger,
            thesis=thesis,
            countertrend=countertrend,
            priority=priority,
            level=level if level.sources else None,
            invalidation_price=invalidation_price,
            risk_cap_applied=risk_cap_applied,
            risk_floor_applied=risk_floor_applied,
            trend_aligned=trend_aligned,
            gate_passed=trend_aligned,
            gate_reasons=(
                [] if trend_aligned else
                ["逆4小时趋势硬否决"] if countertrend else ["4H趋势强度不足（需顺势bias≥0.38）或EMA未同向，不推送"]
            ),
        )
        plan.score_parts = score_plan(plan, states, fibs, funding_rate, atr5, flow_context=flow_context)
        plan.score = sum(plan.score_parts.values())
        plans.append(plan)
    return plans


def _score_plan_legacy(plan: Plan, states: dict[str, TimeframeState], fibs: dict[str, dict[str, Any] | None], funding_rate: float, atr5: float) -> dict[str, int]:
    sign = 1 if plan.side == "long" else -1
    s4, s1, s15, s5 = (states[x] for x in TFS)

    # 1. Higher-timeframe trend (25)
    big = round(25.0 * clamp(max(0.0, sign * s4.bias), 0.0, 1.0))

    # 2. Cross-timeframe resonance (20)
    wbias = 0.40 * s1.bias + 0.35 * s15.bias + 0.25 * s5.bias
    resonance = round(20.0 * clamp((1.0 + sign * wbias) / 2.0))

    # 3. Price action / quality of the structural location (15)
    level_quality = min(1.0, (plan.level.weight if plan.level else 0.0) / 4.0)
    recent_move = clamp(sign * (s5.bars[-1].close - s5.bars[-4].close) / max(atr5, 1e-12) / 1.2)
    pattern = (recent_move + 1.0) / 2.0
    price_action = round(15.0 * clamp(0.58 * level_quality + 0.42 * pattern))

    # 4. Volume / flow proxy (15)
    flow_raw = 0.6 * s1.signed_volume + 0.4 * s1.taker_imbalance
    flow_aligned = clamp(sign * flow_raw)
    # Positive funding = crowded longs, a contrarian tailwind for shorts.
    fund_aligned = clamp(-sign * funding_rate / 0.0005)
    volume_flow = round(15.0 * clamp(0.80 * (flow_aligned + 1.0) / 2.0 + 0.20 * (fund_aligned + 1.0) / 2.0))

    # 5. Momentum / exhaustion (10)
    # In a trend-continuation plan, momentum in the trend direction is a
    # tailwind. In a countertrend reversal plan, we instead look for
    # overbought/oversold conditions and a turn in the MACD histogram.
    trend_aligned = sign * s4.bias > 0.15
    if trend_aligned:
        rsi_fav = clamp(sign * (s15.rsi - 50.0) / 20.0)
        macd_level = clamp(sign * s15.macd_hist / max(atr5 * 0.25, 1e-12))
        hist_turn = clamp(sign * s15.macd_hist_slope / max(atr5 * 0.18, 1e-12))
        momentum_raw = 0.50 * rsi_fav + 0.30 * macd_level + 0.20 * hist_turn
    else:
        if sign < 0:
            rsi_fav = clamp((s15.rsi - 50.0) / 20.0)
        else:
            rsi_fav = clamp((50.0 - s15.rsi) / 20.0)
        hist_turn = clamp(sign * s15.macd_hist_slope / max(atr5 * 0.18, 1e-12))
        momentum_raw = 0.55 * rsi_fav + 0.45 * hist_turn
    momentum = round(10.0 * clamp((momentum_raw + 1.0) / 2.0))

    # 6. Fibonacci confluence (10)
    leg = fibs.get("down" if sign < 0 else "up")
    fib_pts = 0
    if leg:
        levels = list(leg["levels"].values())[:4]
        dist = min(abs(plan.entry - p) for p in levels)
        fib_pts = round(10.0 * max(0.0, 1.0 - dist / max(0.45 * atr5, 1e-12)))

    # 7. Liquidity position (5)
    liq = round(5.0 * clamp(plan.level.weight / 3.0)) if plan.level else 0
    return {
        "大周期趋势": int(big),
        "多周期共振": int(resonance),
        "裸K结构": int(price_action),
        "量价资金面": int(volume_flow),
        "动能判断": int(momentum),
        "斐波那契": int(fib_pts),
        "流动性位置": int(liq),
    }


def _find_fair_value_gaps(states: dict[str, TimeframeState]) -> list[dict[str, Any]]:
    """Three-candle ICT fair-value gaps from recent closed candles."""
    zones: list[dict[str, Any]] = []
    for tf in ("15m", "5m"):
        bars = states[tf].bars
        n = len(bars)
        for i in range(max(2, n - 42), n):
            left, right = bars[i - 2], bars[i]
            if right.low > left.high:
                lo, hi, direction = left.high, right.low, "long"
                mitigated = any(b.low <= lo for b in bars[i + 1:])
            elif right.high < left.low:
                lo, hi, direction = right.high, left.low, "short"
                mitigated = any(b.high >= hi for b in bars[i + 1:])
            else:
                continue
            if not mitigated:
                zones.append({"kind": "FVG", "tf": tf, "direction": direction, "low": lo, "high": hi, "age": n - 1 - i})
    return zones


def _find_order_blocks(states: dict[str, TimeframeState]) -> list[dict[str, Any]]:
    """Order-block approximation: last opposite candle before a displacement."""
    zones: list[dict[str, Any]] = []
    for tf in ("15m", "5m"):
        bars = states[tf].bars
        n = len(bars)
        for i in range(max(0, n - 44), n - 3):
            c = bars[i]
            if c.close < c.open:
                for j in range(i + 1, min(n, i + 4)):
                    if bars[j].close > c.high:
                        if not any(b.low < c.low for b in bars[j + 1:]):
                            zones.append({"kind": "OB", "tf": tf, "direction": "long", "low": c.low, "high": c.high, "age": n - 1 - i})
                        break
            elif c.close > c.open:
                for j in range(i + 1, min(n, i + 4)):
                    if bars[j].close < c.low:
                        if not any(b.high > c.high for b in bars[j + 1:]):
                            zones.append({"kind": "OB", "tf": tf, "direction": "short", "low": c.low, "high": c.high, "age": n - 1 - i})
                        break
    return zones


def _nearest_zone_score(zones: list[dict[str, Any]], direction: str, entry: float, atr5: float) -> tuple[float, dict[str, Any] | None]:
    best_score, best_zone = 0.0, None
    for z in zones:
        if z["direction"] != direction:
            continue
        if z["low"] <= entry <= z["high"]:
            dist = 0.0
        else:
            dist = min(abs(entry - z["low"]), abs(entry - z["high"]))
        proximity = clamp(1.0 - dist / max(0.85 * atr5, 1e-12), 0.0, 1.0)
        recency = clamp(1.0 - z["age"] / 42.0, 0.0, 1.0)
        score = 0.75 * proximity + 0.25 * recency
        if score > best_score:
            best_score, best_zone = score, z
    return best_score, best_zone


def _historical_wick_score(plan: Plan, states: dict[str, TimeframeState], atr5: float) -> tuple[float, dict[str, Any]]:
    """Historical pivot confluence and actual rejection-wick touches at this level."""
    level = plan.level
    if level is None:
        return 0.0, {"level_weight": 0.0, "touches": 0, "wick_touches": 0}
    hist = clamp(0.60 * min(1.0, level.weight / 8.0) + 0.40 * min(1.0, level.touches / 8.0), 0.0, 1.0)
    wick_count = 0
    tol = max(atr5 * 0.18, plan.entry * 0.0005)
    for tf in ("15m", "5m"):
        for bar in states[tf].bars[-24:]:
            rng = bar.high - bar.low
            if rng <= 0 or not (bar.low - tol <= level.price <= bar.high + tol):
                continue
            lower_wick = min(bar.open, bar.close) - bar.low
            upper_wick = bar.high - max(bar.open, bar.close)
            if plan.side == "long" and lower_wick / rng >= 0.32:
                wick_count += 1
            elif plan.side == "short" and upper_wick / rng >= 0.32:
                wick_count += 1
    wick = clamp(wick_count / 4.0, 0.0, 1.0)
    return clamp(0.65 * hist + 0.35 * wick, 0.0, 1.0), {
        "level_weight": round(level.weight, 2), "touches": level.touches,
        "wick_touches": wick_count, "historical_score": round(hist, 3),
    }


def _liquidity_flow_score(plan: Plan, states: dict[str, TimeframeState], atr5: float, flow: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    """Liquidity sweep / trap evidence plus actual funding, OI and CVD alignment."""
    sign = 1 if plan.side == "long" else -1
    level_price = plan.level.price if plan.level else plan.entry
    bars = states["5m"].bars
    sweep_best = 0.0
    for idx, bar in enumerate(bars[-30:]):
        rng = bar.high - bar.low
        if rng <= 0:
            continue
        if sign > 0 and bar.low < level_price < bar.close:
            depth = clamp((level_price - bar.low) / max(atr5, 1e-12), 0.0, 1.0)
            close_loc = clamp((bar.close - bar.low) / rng, 0.0, 1.0)
            recency = clamp(1.0 - (len(bars[-30:]) - 1 - idx) / 30.0, 0.0, 1.0)
            sweep_best = max(sweep_best, (0.55 * depth + 0.45 * close_loc) * (0.55 + 0.45 * recency))
        elif sign < 0 and bar.high > level_price > bar.close:
            depth = clamp((bar.high - level_price) / max(atr5, 1e-12), 0.0, 1.0)
            close_loc = clamp((bar.high - bar.close) / rng, 0.0, 1.0)
            recency = clamp(1.0 - (len(bars[-30:]) - 1 - idx) / 30.0, 0.0, 1.0)
            sweep_best = max(sweep_best, (0.55 * depth + 0.45 * close_loc) * (0.55 + 0.45 * recency))
    funding = flow.get("funding_rate")
    cvd = flow.get("cvd_proxy")
    oi_chg = flow.get("oi_change_pct")
    if cvd is None:
        # V2 data-quality principle: an unavailable flow metric earns zero
        # alignment credit, never a made-up neutral half point.
        cvd_align = 0.0
    else:
        cvd_align = clamp((1.0 + sign * cvd) / 2.0, 0.0, 1.0)
    if funding is None or flow.get("funding_available") is False:
        funding_align = 0.0
    else:
        funding_align = clamp((1.0 - sign * funding / 0.0005) / 2.0, 0.0, 1.0)
    price_chg = 0.0
    if len(bars) >= 13 and bars[-13].close > 0:
        price_chg = (bars[-1].close / bars[-13].close - 1.0) * 100.0
    if oi_chg is None:
        oi_align = 0.0
    else:
        directional_price = sign * price_chg
        if oi_chg > 0.15:
            oi_align = 0.85 if directional_price > 0.05 else 0.15 if directional_price < -0.05 else 0.5
        elif oi_chg < -0.15:
            oi_align = 0.60 if directional_price > 0.05 else 0.20 if directional_price < -0.05 else 0.5
        else:
            oi_align = 0.5
    flow_raw = clamp(0.50 * cvd_align + 0.25 * funding_align + 0.25 * oi_align, 0.0, 1.0)
    raw = clamp(0.60 * sweep_best + 0.40 * flow_raw, 0.0, 1.0)
    return raw, {
        "sweep_score": round(sweep_best, 3), "cvd_alignment": round(cvd_align, 3),
        "funding_alignment": round(funding_align, 3), "oi_alignment": round(oi_align, 3),
        "price_change_60m_pct": round(price_chg, 3),
    }


def _detect_123(states: dict[str, TimeframeState]) -> list[dict[str, Any]]:
    """Detect Sperandeo-style 1-2-3 reversal points on closed 15M/5M candles.

    Bullish 1-2-3: down-trend into swing low P1, rebound P2, higher/equal
    retest P3, then a close above P2 confirms. Bearish is the mirror.
    The trigger is P2; the pattern is invalid on a close beyond P3.
    """
    patterns: list[dict[str, Any]] = []
    for tf in ("15m", "5m"):
        st = states[tf]
        bars = st.bars
        n = len(bars)
        if n < 55:
            continue
        e20, e50 = ema([b.close for b in bars], 20), ema([b.close for b in bars], 50)
        raw = sorted(st.swing_highs + st.swing_lows, key=lambda p: p.index)
        piv: list[SwingPoint] = []
        for p in raw:
            if p.index < n - 55:
                continue
            if piv and piv[-1].kind == p.kind:
                if (p.kind == "high" and p.price > piv[-1].price) or (p.kind == "low" and p.price < piv[-1].price):
                    piv[-1] = p
            else:
                piv.append(p)
        for i in range(len(piv) - 2):
            a, b, c = piv[i], piv[i + 1], piv[i + 2]
            if c.index <= b.index or b.index <= a.index:
                continue
            if a.kind == "low" and b.kind == "high" and c.kind == "low":
                direction, label = "long", "123底反转"
                downtrend_at_p1 = e20[a.index] < e50[a.index]
                enough_retrace = b.price - a.price >= 0.35 * st.atr
                if not (downtrend_at_p1 and enough_retrace):
                    continue
                tolerance = max(0.06 * st.atr, a.price * 0.0008)
                if c.price < a.price - tolerance or c.price >= b.price:
                    continue
                trial = c.price < a.price
                trigger, invalid = b.price, c.price
                confirm_idx = next((j for j in range(c.index + 1, n) if bars[j].close > trigger), None)
                invalid_after = confirm_idx is not None and any(bars[j].close < invalid for j in range(confirm_idx + 1, n))
            elif a.kind == "high" and b.kind == "low" and c.kind == "high":
                direction, label = "short", "123顶反转"
                uptrend_at_p1 = e20[a.index] > e50[a.index]
                enough_retrace = a.price - b.price >= 0.35 * st.atr
                if not (uptrend_at_p1 and enough_retrace):
                    continue
                tolerance = max(0.06 * st.atr, a.price * 0.0008)
                if c.price > a.price + tolerance or c.price <= b.price:
                    continue
                trial = c.price > a.price
                trigger, invalid = b.price, c.price
                confirm_idx = next((j for j in range(c.index + 1, n) if bars[j].close < trigger), None)
                invalid_after = confirm_idx is not None and any(bars[j].close > invalid for j in range(confirm_idx + 1, n))
            else:
                continue
            if confirm_idx is not None:
                status = "invalid_after_confirmation" if invalid_after else "confirmed"
            elif (bars[-1].close < invalid) if direction == "long" else (bars[-1].close > invalid):
                status = "invalid"
            else:
                status = "forming"
            patterns.append({
                "tf": tf, "direction": direction, "name": label, "status": status,
                "p1": round(a.price, 10), "p2": round(b.price, 10), "p3": round(c.price, 10),
                "trial": trial, "trigger": round(trigger, 10), "invalid": round(invalid, 10),
                "p1_index": a.index, "p2_index": b.index, "p3_index": c.index,
                "confirmed_index": confirm_idx, "age_bars": n - 1 - c.index,
            })
    # Keep only the newest completed/forming attempt for each timeframe and
    # direction. Older overlapping triples are historical evidence, not a
    # current reversal signal.
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for item in patterns:
        key = (item["tf"], item["direction"])
        if key not in latest or item["p3_index"] > latest[key]["p3_index"]:
            latest[key] = item
    return sorted(latest.values(), key=lambda p: (p["p3_index"], p["tf"]), reverse=True)


def _dow_kline_score(plan: Plan, states: dict[str, TimeframeState], atr5: float,
                     reversals123: list[dict[str, Any]] | None = None) -> tuple[float, dict[str, Any]]:
    sign = 1 if plan.side == "long" else -1
    s15, s5 = states["15m"], states["5m"]
    dow_signal = 0
    if len(s15.swing_highs) >= 2 and len(s15.swing_lows) >= 2:
        hh = s15.swing_highs[-1].price > s15.swing_highs[-2].price
        hl = s15.swing_lows[-1].price > s15.swing_lows[-2].price
        if hh and hl:
            dow_signal = 1
        elif not hh and not hl:
            dow_signal = -1
    dow_align = clamp(0.5 + 0.5 * sign * dow_signal, 0.0, 1.0)
    bars = s5.bars[-10:]
    bulls: list[str] = []
    bears: list[str] = []
    for i in range(1, len(bars)):
        cur, prev = bars[i], bars[i - 1]
        rng = cur.high - cur.low
        if rng <= 0:
            continue
        body = abs(cur.close - cur.open)
        lower_wick = min(cur.open, cur.close) - cur.low
        upper_wick = cur.high - max(cur.open, cur.close)
        if cur.close > cur.open and prev.close < prev.open and cur.open <= prev.close and cur.close >= prev.open:
            bulls.append("看涨吞没")
        if cur.close < cur.open and prev.close > prev.open and cur.open >= prev.close and cur.close <= prev.open:
            bears.append("看跌吞没")
        if lower_wick >= 0.5 * rng and body <= 0.35 * rng:
            bulls.append("锤子/长下影")
        if upper_wick >= 0.5 * rng and body <= 0.35 * rng:
            bears.append("射击之星/长上影")
    if len(s5.swing_lows) >= 2 and s5.swing_lows[-1].price < s5.swing_lows[-2].price and s5.close > s5.swing_lows[-2].price:
        bulls.append("2B底")
    if len(s5.swing_highs) >= 2 and s5.swing_highs[-1].price > s5.swing_highs[-2].price and s5.close < s5.swing_highs[-2].price:
        bears.append("2B顶")
    relevant = bulls if sign > 0 else bears
    pattern_raw = clamp(min(1.0, 0.55 + 0.15 * len(set(relevant))) if relevant else 0.20, 0.0, 1.0)
    reversals123 = reversals123 if reversals123 is not None else _detect_123(states)
    # A signal older than 24 bars (2h on 5m, 6h on 15m) remains documented
    # but is stale for entry scoring.
    recent_123 = [p for p in reversals123 if p["age_bars"] <= 24 and p["status"] in ("confirmed", "forming")]
    own_123 = [p for p in recent_123 if p["direction"] == plan.side]
    opposite_123 = [p for p in recent_123 if p["direction"] != plan.side]
    pattern_adjustment = 0.0
    if own_123:
        strongest = max(own_123, key=lambda p: (p["status"] == "confirmed", p["tf"] == "15m", -p["age_bars"]))
        pattern_adjustment += 0.25 if strongest["status"] == "confirmed" else 0.15
        relevant.append(f"{strongest['name']}·{strongest['status']}")
    if opposite_123:
        pattern_adjustment -= 0.15
    pattern_raw = clamp(pattern_raw + pattern_adjustment, 0.0, 1.0)
    raw = clamp(0.45 * dow_align + 0.55 * pattern_raw, 0.0, 1.0)
    return raw, {
        "dow_signal": "higher-high/higher-low" if dow_signal > 0 else "lower-high/lower-low" if dow_signal < 0 else "range/mixed",
        "dow_alignment": round(dow_align, 3), "patterns": sorted(set(relevant)),
        "patterns_123": reversals123,
    }


def score_plan(plan: Plan, states: dict[str, TimeframeState], fibs: dict[str, dict[str, Any] | None],
               funding_rate: float, atr5: float, flow_context: dict[str, Any] | None = None) -> dict[str, int]:
    """Seven-factor evidence score requested by the trader (total 100)."""
    sign = 1 if plan.side == "long" else -1
    s4, s1, s15, s5 = (states[x] for x in TFS)
    flow = dict(flow_context or {})
    flow["funding_rate"] = funding_rate
    fvgs = _find_fair_value_gaps(states)
    obs = _find_order_blocks(states)
    hist_raw, hist_ev = _historical_wick_score(plan, states, atr5)
    liq_raw, liq_ev = _liquidity_flow_score(plan, states, atr5, flow)
    trend_raw = clamp((1.0 + sign * (0.60 * s4.bias + 0.40 * s1.bias)) / 2.0, 0.0, 1.0)
    fvg_raw, fvg_zone = _nearest_zone_score(fvgs, plan.side, plan.entry, atr5)
    ob_raw, ob_zone = _nearest_zone_score(obs, plan.side, plan.entry, atr5)
    ict_raw = clamp(0.55 * fvg_raw + 0.45 * ob_raw, 0.0, 1.0)
    signed_flow = 0.60 * s1.signed_volume + 0.40 * s5.signed_volume
    volume_align = clamp((1.0 + sign * signed_flow) / 2.0, 0.0, 1.0)
    if sign * s4.bias > 0.15:
        rsi_fav = clamp(sign * (s15.rsi - 50.0) / 20.0)
        macd_level = clamp(sign * s15.macd_hist / max(atr5 * 0.25, 1e-12))
        hist_turn = clamp(sign * s15.macd_hist_slope / max(atr5 * 0.18, 1e-12))
        momentum_raw = 0.50 * rsi_fav + 0.30 * macd_level + 0.20 * hist_turn
    else:
        rsi_fav = clamp(sign * (s15.rsi - 50.0) / 20.0) if sign < 0 else clamp((50.0 - s15.rsi) / 20.0)
        hist_turn = clamp(sign * s15.macd_hist_slope / max(atr5 * 0.18, 1e-12))
        momentum_raw = 0.55 * rsi_fav + 0.45 * hist_turn
    momentum_align = clamp((1.0 + momentum_raw) / 2.0, 0.0, 1.0)
    vm_raw = clamp(0.45 * volume_align + 0.55 * momentum_align, 0.0, 1.0)
    dow_raw, dow_ev = _dow_kline_score(plan, states, atr5)
    leg = fibs.get("down" if sign < 0 else "up")
    fib_raw = 0.0
    if leg:
        levels = list(leg["levels"].values())[:4]
        dist = min(abs(plan.entry - p) for p in levels)
        fib_raw = clamp(1.0 - dist / max(0.45 * atr5, 1e-12), 0.0, 1.0)
    parts = {
        "历史转折点与针头位置": round(25.0 * hist_raw),
        "流动性清扫与诱多诱空": round(20.0 * liq_raw),
        "4小时及1小时趋势结构": round(15.0 * trend_raw),
        "ICT订单块与FVG缺口": round(15.0 * ict_raw),
        "成交量与MACD动能": round(10.0 * vm_raw),
        "道氏理论及K线形态": round(10.0 * dow_raw),
        "斐波那契辅助验证": round(5.0 * fib_raw),
    }
    plan.evidence = {
        **hist_ev, **liq_ev,
        "trend_alignment": round(trend_raw, 3),
        "fvg_score": round(fvg_raw, 3), "fvg_zone": fvg_zone,
        "ob_score": round(ob_raw, 3), "ob_zone": ob_zone,
        "volume_alignment": round(volume_align, 3), "momentum_alignment": round(momentum_align, 3),
        **dow_ev, "fib_score": round(fib_raw, 3),
    }
    return {k: int(v) for k, v in parts.items()}


def _eight_steps(states: dict[str, TimeframeState], best: Plan, r1: Level, r2: Level, s1: Level, s2: Level, levels_above: list[Level], tick: float) -> list[tuple[str, str]]:
    s4, s1h, s15 = states["4h"], states["1h"], states["15m"]
    htf_text = "空头趋势" if s4.bias <= -0.25 else "多头趋势" if s4.bias >= 0.25 else "震荡市"
    if s4.bias < 0 and s1h.bias > 0:
        transmission = f"1小时{ s1h.label }，尚未扭转4小时空头结构"
    elif s4.bias > 0 and s1h.bias < 0:
        transmission = f"1小时{ s1h.label }，尚未扭转4小时多头结构"
    elif s4.bias * s1h.bias > 0:
        transmission = f"1小时{ s1h.label }，向4小时方向传导"
    else:
        transmission = f"1小时{ s1h.label }，周期方向分化"
    if s4.bias * s1h.bias < -0.01 and abs(s4.bias) > 0.2 and abs(s1h.bias) > 0.08:
        divergence = "大空小多" if s4.bias < 0 else "大多小空"
    elif s4.bias * s1h.bias > 0.01:
        divergence = "大小周期同向"
    else:
        divergence = "方向暂不明确"
    if abs(s4.bias) >= 0.25:
        validation = "4小时结构尚未出现反向确认" if sign_opposite(s4.bias, best.side) else "4小时趋势方向仍在"
    else:
        validation = "大级别尚未给出趋势方向"
    resist_text = f"{fmt_price(r1.price, tick)}—{fmt_price(r2.price, tick)} 附近"
    high_tf_levels = [l for l in levels_above if any(x.startswith("4小时") for x in l.sources)]
    if high_tf_levels:
        chosen = min(high_tf_levels, key=lambda x: abs(x.price - r2.price))
        lo = min(chosen.price, r2.price)
        hi = max(chosen.price, r2.price)
        if hi - lo <= tick:
            resist_text = f"{fmt_price(lo, tick)} 附近"
        else:
            resist_text = f"{fmt_price(lo, tick)}—{fmt_price(hi, tick)} 附近"
    test_text = "测试短线压力" if r1.price - states["5m"].close < s15.atr * 1.8 else "仍在区间内运行"
    if s4.bias < -0.15 and s1h.bias > 0.05:
        resonance_text = "尚未共振，等待小周期转空"
    elif s4.bias > 0.15 and s1h.bias < -0.05:
        resonance_text = "尚未共振，等待小周期转多"
    elif s4.bias * s1h.bias > 0.02:
        resonance_text = "大小周期部分共振"
    else:
        resonance_text = "等待方向选择"
    if best.kind in ("反弹受阻空", "高位诱多空"):
        chain = "等待反弹受阻、流动性清扫及反转确认"
    else:
        chain = "等待回踩止跌、承接确认及反转 K 线"
    return [
        ("大周期定基调", htf_text),
        ("周期传导", transmission),
        ("周期背离", divergence),
        ("跨周期验证", validation),
        ("高周期压制", resist_text),
        ("低周期试突破", test_text),
        ("周期共振", resonance_text),
        ("时序确认链", chain),
    ]


def sign_opposite(bias: float, side: str) -> bool:
    return (bias > 0 and side == "short") or (bias < 0 and side == "long")


def _primary_direction(states: dict[str, TimeframeState], best: Plan) -> str:
    s4, s1, s15, s5 = (states[x] for x in TFS)
    if best.side == "long":
        if s4.bias <= -0.15:
            return "抢反弹多"
        if s4.bias >= 0.15 and s1.bias < -0.03:
            return "回踩确认多"
        if s4.bias >= 0.25:
            return "顺势回踩多"
        return "区间试多"
    if s4.bias >= 0.15:
        return "逆势摸顶空"
    if s4.bias <= -0.15 and s1.bias > 0.03:
        return "反弹确认空"
    if s4.bias <= -0.25:
        return "顺势反弹空"
    return "区间等待方向"


def _role_table(states: dict[str, TimeframeState], best: Plan, price: float, tick: float, score: int,
                leverage: float = 200.0, min_loss_pct: float = 120.0, max_loss_pct: float = 200.0,
                min_price_stop_pct: float = 0.6, max_price_stop_pct: float = 1.0,
                account_equity_usdt: float = 10_000.0, margin_per_trade_usdt: float = 100.0) -> list[tuple[str, str]]:
    s4, s1, s15 = states["4h"], states["1h"], states["15m"]
    short = best.side == "short"
    if s4.bias <= -0.25:
        ta = "4小时空头趋势尚未反转，反弹先按修复看待"
    elif s4.bias >= 0.25:
        ta = "4小时多头趋势仍在，回踩先按修复看待"
    else:
        ta = "4小时缺乏单边方向，以区间思路为主"
    if short:
        bull = f"小周期仍有反弹空间，上方先看 {fmt_price(best.entry, tick)} 附近压力"
        bear = f"关注 {fmt_price(best.entry, tick)} 附近诱多反转与冲高回落"
        trader = f"不在 {fmt_price(price, tick)} 中间位置追空，等待 {best.kind} 触发"
        risk = f"EasiCoin最大{leverage:.0f}x，保证金止损区间{min_loss_pct:.0f}%-{max_loss_pct:.0f}%（价格止损{min_price_stop_pct:.2f}%-{max_price_stop_pct:.2f}%），盈亏比1:{best.rr1:.2f}（要求≥1.5）；本金{account_equity_usdt:.0f}U，每单保证金{margin_per_trade_usdt:.0f}U，触发前不追价；评分 {score}/100 仅为技术筛选"
        pm = f"优先观察 {best.entry:.{price_decimals(tick)}f} {best.kind}，未确认则观望"
    else:
        bull = f"关注 {fmt_price(best.entry, tick)} 附近承接与止跌反转结构"
        if s4.bias > 0.25:
            bear = f"短线反弹接近上方压力，失守 {fmt_price(best.entry, tick)} 则回踩确认失败"
        else:
            bear = f"大周期仍有压制，反弹至 {fmt_price(best.entry, tick)} 附近需防再次回落"
        trader = f"不在 {fmt_price(price, tick)} 中间位置追多，等待 {best.kind} 触发"
        risk = f"EasiCoin最大{leverage:.0f}x，保证金止损区间{min_loss_pct:.0f}%-{max_loss_pct:.0f}%（价格止损{min_price_stop_pct:.2f}%-{max_price_stop_pct:.2f}%），盈亏比1:{best.rr1:.2f}（要求≥1.5）；本金{account_equity_usdt:.0f}U，每单保证金{margin_per_trade_usdt:.0f}U，触发前不追价；评分 {score}/100 仅为技术筛选"
        pm = f"优先观察 {best.entry:.{price_decimals(tick)}f} {best.kind}，未确认则观望"
    return [
        ("TA技术分析师", ta),
        ("Bull多头研究员", bull),
        ("Bear空头研究员", bear),
        ("Trader交易员", trader),
        ("Risk风控经理", risk),
        ("PM决策经理", pm),
    ]


def _scenario_text(
    states: dict[str, TimeframeState],
    best: Plan,
    r1: Level,
    r2: Level,
    s1: Level,
    s2: Level,
    tick: float,
    price: float,
    order_step: float | None = None,
) -> str:
    sign = 1 if best.side == "long" else -1
    step = float(order_step) if order_step and order_step > 0 else tick
    entry = fmt_price(best.entry, step)
    inv = fmt_price(best.invalidation_price, step)
    tp1 = fmt_price(best.tp1, step)
    if best.side == "short":
        main = (
            f"主情景（{best.kind}）：价格反抽 {entry} 附近，出现扫流动性/假突破后回落，"
            f"按至少1:1.5的盈亏比看目标 {tp1}（本单1:{best.rr1:.2f}）。"
        )
        alt = (
            f"备选情景（突破延续）：15分钟收盘站稳 {inv} 上方，则该空单逻辑失效，取消观察；"
            f"不立即反手，等待重新回踩确认支撑后再评估。"
        )
    else:
        main = (
            f"主情景（{best.kind}）：价格回踩 {entry} 附近，出现止跌收回后反弹，"
            f"按至少1:1.5的盈亏比看目标 {tp1}（本单1:{best.rr1:.2f}）。"
        )
        alt = (
            f"备选情景（破位延续）：15分钟收盘跌破 {inv} 下方，则该多单逻辑失效，取消观察；"
            f"不立即反手，等待反抽受阻后再评估。"
        )
    return "```mermaid\nflowchart TD\n" \
           f"    A[\"现价 {fmt_price(price, tick)}\"] --> B{{\"到达单点 {entry}？\"}}\n" \
           "    B -->|\"未到 / 无确认\"| W[\"观望，不追单\"]\n" \
           f"    B -->|\"触发确认\"| M[\"主情景：{best.kind}\"]\n" \
           f"    M --> T1[\"TP1 {tp1}\"]\n" \
           f"    B -->|\"结构反向突破\"| X[\"逻辑失效：取消观察\"]\n" \
           "```\n\n" + main + "\n\n" + alt


def _apply_hard_gates(plans: list[Plan], states: dict[str, TimeframeState], all_levels: list[Level],
                      price: float, tick: float, atr5: float, order_step: float | None = None) -> None:
    """Hard gates added after the custom score: being high-scoring is not enough.

    * 4H needs a strong aligned trend (bias>=0.38) AND aligned EMA stack.
    * Entry cannot be only a hair below/above spot: gap >=0.25 stop distance.
    * TP1 must fit before the nearest opposing pivot cluster (buffer kept).
    * Radar candidates must pass the V2 closed-bar timing chain stage 3;
      the stop must contain the sweep extreme plus safety buffer.
    """
    frames = {tf: states[tf].bars for tf in TFS}
    step = float(order_step) if order_step and order_step > 0 else tick
    buffer = max(2 * step, 0.1 * atr5)
    ignore = max(2 * step, 0.05 * atr5)
    for plan in plans:
        sign = 1 if plan.side == "long" else -1
        reasons = list(plan.gate_reasons)
        plan.entry_distance_r = abs(price - plan.entry) / plan.stop_distance if plan.stop_distance > 0 else 0.0
        if plan.entry_distance_r < 0.25:
            reasons.append(f"入场距现价仅{plan.entry_distance_r:.2f}R（<0.25R），属于追单位置")
        obstacles: list[Level] = []
        if plan.side == "long":
            obstacles = [x for x in all_levels if x.high_sources and x.weight >= 2.0
                         and plan.entry + ignore < x.price < plan.tp1]
            obstacles.sort(key=lambda x: x.price)
        else:
            obstacles = [x for x in all_levels if x.low_sources and x.weight >= 2.0
                         and plan.tp1 < x.price < plan.entry - ignore]
            obstacles.sort(key=lambda x: x.price, reverse=True)
        if obstacles:
            first = obstacles[0]
            room = abs(first.price - plan.entry) - buffer
            required = plan.tp1_distance
            plan.structural_target_ok = False
            plan.blocking_levels = [{"price": x.price, "weight": round(x.weight, 2), "touches": x.touches,
                                     "sources": x.sources} for x in obstacles[:4]]
            reasons.append(
                f"TP1前存在反向结构位{first.price:g}（权重{first.weight:.1f}），"
                f"扣除缓冲后结构空间约{room:.8g}，不足所需{required:.8g}；止盈不能穿过该阻力"
            )
        seq = radar_sequence_stage(frames, plan.side, plan.entry, step, plan.stop_distance, atr5)
        plan.sequence_stage = int(seq["stage"])
        plan.sequence_msg = str(seq["message"])
        plan.sequence_events = dict(seq["events"])
        if plan.sequence_stage != 3:
            reasons.append(f"V2硬时序未通过（阶段{plan.sequence_stage}）：{plan.sequence_msg}")
        ext = seq.get("extreme")
        if plan.sequence_stage >= 1 and ext is not None:
            safety = (ext - plan.stop) * sign
            if safety < buffer:
                reasons.append(f"止损未包住清扫极值{ext:g}并留足安全缓冲")
        plan.gate_reasons = list(dict.fromkeys(reasons))
        if plan.gate_reasons:
            plan.gate_passed = False
        if plan.gate_passed:
            plan.priority = "通过4H强势/结构空间/V2硬时序，仅待触发"


def analyze_symbol(
    symbol: str,
    base: str,
    frames: dict[str, list[Candle]],
    price: float,
    tick: float,
    quote_volume: float,
    price_change_pct: float,
    funding_rate: float = 0.0,
    mark_price: float = 0.0,
    min_volume: float = 1_000_000.0,
    risk_mode: str = "atr",
    provider: str = "binance",
    leverage: float = 200.0,
    leverage_source: str = "manual",
    min_loss_pct: float = 120.0,
    max_loss_pct: float = 200.0,
    account_equity_usdt: float = 10_000.0,
    margin_per_trade_usdt: float = 100.0,
    open_interest_usd: float | None = None,
    open_interest_contracts: float | None = None,
    oi_change_pct: float | None = None,
    oi_window: str = "12×5m",
    taker_buy_ratio: float | None = None,
    cvd_proxy: float | None = None,
    derivatives_source: str = "",
    derivatives_note: str = "",
    funding_available: bool | None = None,
) -> SymbolAnalysis:
    if price <= 0 or tick <= 0:
        raise ValueError("price and tick must be positive")
    if leverage <= 0 or min_loss_pct <= 0 or max_loss_pct <= 0 or min_loss_pct > max_loss_pct:
        raise ValueError("leverage and loss-percent band must be positive, with min <= max")
    if account_equity_usdt <= 0 or margin_per_trade_usdt <= 0:
        raise ValueError("account_equity_usdt and margin_per_trade_usdt must be positive")
    min_price_stop_pct = min_loss_pct / leverage
    max_price_stop_pct = max_loss_pct / leverage
    step = order_price_step(base, tick)
    states = {tf: analyze_timeframe(tf, frames[tf]) for tf in TFS}
    label_timeframes(states)
    price_action = analyze_price_action(states)
    atr5 = states["5m"].atr
    all_levels, above, below = build_levels(states, price, atr5)
    r1, r2, s1, s2 = _actionable_levels(above, below, price, atr5, tick)
    fibs = find_fib_legs(states)
    plans = _build_plans(
        states, price, tick, r1, r2, s1, s2, fibs, funding_rate,
        risk_mode=risk_mode, min_price_stop_pct=min_price_stop_pct,
        max_price_stop_pct=max_price_stop_pct,
        order_step=step,
        flow_context={
            "funding_rate": funding_rate,
            "funding_available": funding_available,
            "cvd_proxy": cvd_proxy,
            "oi_change_pct": oi_change_pct,
            "taker_buy_ratio": taker_buy_ratio,
            "provider": provider,
        },
    )
    _apply_hard_gates(plans, states, all_levels, price, tick, atr5, order_step=step)
    best = max(plans, key=lambda p: (p.score, p.entry if p.side == "short" else -p.entry))

    # Make sure a short is above the live price and a long below it. If a
    # rounded level crossed the market, that scenario is stale, not a signal.
    valid_plans: list[Plan] = []
    invalid: list[str] = []
    for p in plans:
        if p.side == "short" and p.entry <= price:
            invalid.append(f"{p.kind}：入场位{p.entry}已不在现价上方，视为错过，不追空")
        elif p.side == "long" and p.entry >= price:
            invalid.append(f"{p.kind}：入场位{p.entry}已不在现价下方，视为错过，不追多")
        else:
            valid_plans.append(p)
    # Keep all four in the analysis for display/audit, but the radar's main
    # observation and every push must pass the 4H direction gate first.
    # A high custom score can NEVER outrank/override a countertrend veto.
    aligned_valid = [p for p in valid_plans if p.trend_aligned and p.gate_passed]
    ranked = sorted(aligned_valid, key=lambda p: (p.score, p.entry if p.side == "short" else -p.entry), reverse=True)
    if ranked:
        best = ranked[0]
    else:
        aligned_display = [p for p in plans if p.trend_aligned]
        best = max(aligned_display or plans, key=lambda p: (p.score, p.entry if p.side == "short" else -p.entry))
        best.gate_passed = False
        if not best.trend_aligned:
            extra = "逆4小时趋势硬否决" if best.countertrend else "4H趋势强度不足（需顺势bias≥0.38）或EMA未同向，不推送"
            best.gate_reasons = list(dict.fromkeys(best.gate_reasons + [extra]))
        elif best not in valid_plans:
            best.gate_reasons = list(dict.fromkeys(best.gate_reasons + ["顺势候选的入场位已错过，不追单"]))
    for p in plans:
        if p.score == 0 and p not in valid_plans:
            p.priority = "点位已错过，不追单"
    # Scores of the other candidates remain as computed. Status describes the
    # selected aligned display candidate, never a vetoed higher-scoring plan.
    total = best.score
    status = "强候选·待确认" if total >= 78 else "可跟踪·待确认" if total >= 64 else "观察·待确认" if total >= 50 else "观望"
    eligible = quote_volume >= min_volume and price > 0
    exclusion = "" if eligible else f"24h成交额 {quote_volume:,.0f} USDT 低于筛选门槛 {min_volume:,.0f}"
    primary = _primary_direction(states, best)
    gate_label = "4H方向硬否决" if best.countertrend else "硬门槛未通过"
    operation = (
        f"观望，等待 {best.kind} {fmt_price(best.entry, step)} 确认"
        if best.gate_passed else f"观望，{gate_label}候选不入场、不推送"
    )
    eight = _eight_steps(states, best, r1, r2, s1, s2, above, tick)
    # Put strongest/most relevant resistance in the high-timeframe label.
    roles = _role_table(states, best, price, tick, total, leverage, min_loss_pct, max_loss_pct, min_price_stop_pct, max_price_stop_pct, account_equity_usdt, margin_per_trade_usdt)

    # Narrative sentence, deliberately constrained to measurements.
    if states["4h"].bias < -0.2 and states["1h"].bias > 0.05:
        first = "大周期仍偏空，小周期处于反弹修复"
    elif states["4h"].bias > 0.2 and states["1h"].bias < -0.05:
        first = "大周期仍偏多，小周期进入回调"
    elif states["4h"].bias * states["1h"].bias > 0:
        first = "大小周期方向基本一致"
    else:
        first = "大小周期方向暂时分化"
    if best.gate_passed:
        narrative = (
            f"{first}；4小时结构尚未给出无条件反转信号。15分钟位于"
            f"{fmt_price(states['15m'].range_low, tick)}—{fmt_price(states['15m'].range_high, tick)} 区间，"
            f"当前区间位置约 {states['15m'].range_pos * 100:.0f}%。按顺大势、逆小势原则，"
            f"优先等待 {best.entry:.{price_decimals(step)}f} 的 {best.kind} 单点确认，而不是在中间价追单。"
        )
    else:
        narrative = (
            f"{first}；{gate_label}：{'；'.join(best.gate_reasons)}。"
            "本轮雷达不选单、不推送入场位；四大候选只作复盘对照。"
        )
    scenario = (
        _scenario_text(states, best, r1, r2, s1, s2, tick, price, order_step=step)
        if best.gate_passed else "本轮最高雷达候选被硬否决，仅作复盘证据，不生成交易情景或推送。"
    )
    analysis = SymbolAnalysis(
        symbol=symbol,
        base=base,
        price=price,
        quote_volume=quote_volume,
        price_change_pct=price_change_pct,
        tick_size=tick,
        funding_rate=funding_rate,
        mark_price=mark_price,
        timeframes=states,
        levels_above=above,
        levels_below=below,
        plans=plans,
        primary_direction=primary,
        operation=operation,
        watch=best,
        fib=fibs,
        invalidation_text=(
            f"15分钟收盘{'站上' if best.side == 'short' else '跌破'} {fmt_price(best.invalidation_price, step)} 则逻辑失效，取消该方案，不立即反手。"
            if best.gate_passed else "该候选已被硬否决：本轮不提供入场价、止损止盈计划或推送。"
        ),
        narrative=narrative,
        eight_steps=eight,
        score_parts=best.score_parts,
        score_total=total,
        score_status=status,
        role_table=roles,
        scenario=scenario,
        eligible=eligible,
        exclusion_reason=exclusion,
        invalid_plans=invalid,
        scanner_note="基于已收盘K线的规则化扫描；不含订单簿、清算热力图，未使用未来K线。",
        risk_mode=risk_mode,
        provider=provider,
        leverage=leverage,
        leverage_source=leverage_source,
        min_loss_pct=min_loss_pct,
        max_loss_pct=max_loss_pct,
        account_equity_usdt=account_equity_usdt,
        margin_per_trade_usdt=margin_per_trade_usdt,
        open_interest_usd=open_interest_usd,
        open_interest_contracts=open_interest_contracts,
        oi_change_pct=oi_change_pct,
        oi_window=oi_window,
        taker_buy_ratio=taker_buy_ratio,
        cvd_proxy=cvd_proxy,
        derivatives_source=derivatives_source,
        derivatives_note=derivatives_note,
        funding_available=funding_available is not False,
        price_action=price_action,
        order_step=step,
    )
    return analysis
