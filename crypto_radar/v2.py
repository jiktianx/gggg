"""Read-only Tianci Complete 1-Mode V2 rule review, embedded next to the radar.

This module deliberately does NOT reuse the radar's custom score, ATR stop band
or single-target plans for the V2 verdict.  It evaluates BTC/ETH only, using
the V2 fixed score, hard gates, staged sweep/reclaim/first-retest sequence and
two fixed targets.  The user's later kline-count customisation is kept:
4H150 / 1H200 / 15M250 / 5M300 closed candles.

The original V2 baseline asks for 120–200 candles on every timeframe.
The user explicitly chose 15M250 / 5M300 beyond that upper bound, so results
are labelled "适配行情窗口" and never advertised as an unchanged V2 baseline.
This is a closed-candle research review, not a live order engine.  The
separate Tianci V2 workflow remains responsible for 5M live invalidation.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from .exchange import DEFAULT_LIMITS
from .models import Candle

M = 60_000
TZ = timezone(timedelta(hours=8))
ORDER = ("4h", "1h", "15m", "5m")
DISPLAY = {"4h": "4H", "1h": "1H", "15m": "15M", "5m": "5M"}
STEP_MINUTES = {"4h": 240, "1h": 60, "15m": 15, "5m": 5}
# Fixed USDT price distances from the saved V2 baseline: SL, TP1, TP2, tick.
V2_RULES = {
    "BTC": {"sl": 350.0, "tp1": 600.0, "tp2": 750.0, "tick": 0.1},
    "ETH": {"sl": 12.0, "tp1": 20.0, "tp2": 25.0, "tick": 0.01},
}
V2_NAMES = ("回踩确认多", "深度回调多", "反弹受阻空", "高位诱多空")
V2_WEIGHTS = {
    "大周期趋势": 25, "多周期共振": 20, "裸K结构": 15, "量价资金面": 15,
    "动能": 10, "斐波那契": 10, "流动性": 5,
}
V2_THRESHOLD = 75
V2_DOC_MIN_BARS = {"4h": 120, "1h": 120, "15m": 120, "5m": 120}
# Original V2 lower bound; the user's latest windows are all at least this.
ADAPTED_MIN_BARS = {"4h": 120, "1h": 120, "15m": 120, "5m": 120}


def _window_text() -> str:
    return f"4H{DEFAULT_LIMITS['4h']} / 1H{DEFAULT_LIMITS['1h']} / 15M{DEFAULT_LIMITS['15m']} / 5M{DEFAULT_LIMITS['5m']}"


@dataclass(frozen=True)
class V2Bar:
    t: int  # close boundary: open time + interval
    o: float
    h: float
    l: float
    c: float
    v: float
    delta: float | None = None


def _ema(values: list[float], n: int) -> list[float]:
    alpha = 2.0 / (n + 1.0)
    out = [values[0]]
    for value in values[1:]:
        out.append(out[-1] + alpha * (value - out[-1]))
    return out


def _pivots(bars: list[V2Bar], d: int) -> list[tuple[int, float]]:
    """Confirmed swing extreme, two closed candles on both sides. d=1 low, -1 high."""
    out: list[tuple[int, float]] = []
    for i in range(2, len(bars) - 2):
        values = [b.l if d == 1 else -b.h for b in bars[i - 2:i + 3]]
        if values[2] < min(values[:2]) and values[2] <= min(values[3:]):
            out.append((bars[i].t, values[2] * d))
    return out


def _structure(bars: list[V2Bar]) -> dict[str, Any]:
    closes = [b.c for b in bars]
    fast, slow = _ema(closes, 20)[-1], _ema(closes, 50)[-1]
    diff = [x - y for x, y in zip(_ema(closes, 12), _ema(closes, 26))]
    hist = [x - y for x, y in zip(diff, _ema(diff, 9))]
    highs, lows = _pivots(bars, -1), _pivots(bars, 1)
    trend = 0
    if min(len(highs), len(lows)) >= 2:
        if highs[-1][1] > highs[-2][1] and lows[-1][1] > lows[-2][1]:
            trend = 1
        if highs[-1][1] < highs[-2][1] and lows[-1][1] < lows[-2][1]:
            trend = -1
    atr = statistics.mean(
        max(y.h - y.l, abs(y.h - x.c), abs(y.l - x.c))
        for x, y in zip(bars[-15:-1], bars[-14:])
    )
    prior_mean = statistics.mean(b.v for b in bars[-21:-1])
    vol = bars[-1].v / (prior_mean or math.inf)
    swing = "高低点抬高" if trend == 1 else "高低点降低" if trend == -1 else "高低点未同向"
    align = 1 if closes[-1] > fast > slow else -1 if closes[-1] < fast < slow else 0
    desc = "上涨" if trend == 1 else "下跌" if trend == -1 else "震荡"
    if closes[-1] - closes[-5] > atr and trend <= 0:
        desc += "中反弹"
    elif closes[-5] - closes[-1] > atr and trend >= 0:
        desc += "中回调"
    return {
        "trend": trend, "align": align, "desc": desc, "swing": swing,
        "fast": fast, "slow": slow, "macd": hist[-1],
        "slope": hist[-1] - hist[-2], "atr": atr, "vol": vol,
        "highs": highs, "lows": lows,
    }


def _fib(bars: list[V2Bar]) -> tuple[float | None, float | None, list[tuple[float, float]]]:
    turns = sorted((t, v, d) for d in (1, -1) for t, v in _pivots(bars, d))
    for t, value, d in reversed(turns):
        earlier = [u for u in turns if u[0] < t and u[2] == -d and (u[1] - value) * d > 0]
        if earlier:
            start = earlier[-1][1]
            return start, value, [(r, value + (start - value) * r) for r in (0.382, 0.5, 0.618, 0.786, 1.0)]
    return None, None, []


def _zones(bars: dict[str, list[V2Bar]]) -> tuple[dict[int, list[tuple[float, str]]], float, int]:
    """Candidate levels frozen 30 minutes before the last closed 15M boundary."""
    ref = bars["15m"][-1].t - 30 * M
    past = {tf: [b for b in bs if b.t <= ref] for tf, bs in bars.items()}
    close = past["5m"][-1].c
    atr15 = _structure(past["15m"])["atr"]
    levels: dict[int, list[tuple[float, str]]] = {}
    for d in (1, -1):
        found: list[tuple[float, str]] = []
        for tf, n in (("15m", 48), ("1h", 60), ("4h", 60)):
            bs = past[tf][-n:]
            for t, value in reversed(_pivots(bs, d)):
                if (close - value) * d <= 0:
                    continue
                # An old pivot crossed by a same-timeframe close beyond the
                # 0.15*ATR15 tolerance is stale and not a valid sweep target.
                if any((b.c - value) * d < -atr15 * 0.15 for b in bs if b.t > t):
                    continue
                found.append((value, tf))
        # One price once; a later (higher-timeframe) occurrence overwrites.
        levels[d] = sorted(dict(found).items(), key=lambda item: abs(item[0] - close))
    return levels, atr15, ref


def _pick_levels(levels: list[tuple[float, str]], atr15: float, sl: float) -> list[tuple[float, str] | None]:
    near = levels[0] if levels else None
    if near is None:
        return [None, None]
    far = [z for z in levels if abs(z[0] - near[0]) >= max(atr15 * 0.6, sl * 0.35)]
    return [near, next((z for z in far if z[1] != "15m"), far[0] if far else None)]


def integer_order_levels(
    levels: dict[int, list[tuple[float, str]]],
) -> dict[int, list[tuple[float, str]]]:
    """Snap V2 entry levels to whole-USDT limit-order prices.

    Supports (direction ``1``) round down and resistances (direction ``-1``)
    round up, so a round-number entry stays on the same side of the market.
    The V2 fixed stop/target distances are unchanged.  Levels that snap onto
    the same whole price are merged in their original nearest-first order.
    """
    snapped: dict[int, list[tuple[float, str]]] = {}
    for direction, items in levels.items():
        seen: dict[float, str] = {}
        for value, timeframe in items:
            price = float(math.floor(value) if direction == 1 else math.ceil(value))
            if price <= 0:
                price = value
            if price not in seen:
                seen[price] = timeframe
        snapped[direction] = list(seen.items())
    return snapped


def _ob(bars: list[V2Bar], d: int) -> tuple[float, float] | None:
    """V2 approximation: body closes beyond prior 5-bar extreme, then last opposite candle."""
    for i in range(len(bars) - 1, max(5, len(bars) - 45), -1):
        edge = max(b.h if d == 1 else -b.l for b in bars[i - 5:i])
        if bars[i].c * d <= edge:
            continue
        for b in reversed(bars[i - 5:i]):
            if (b.c - b.o) * d < 0:
                opposite = b.l if d == 1 else b.h
                if all((x.c - opposite) * d >= 0 for x in bars[i:]):
                    return b.l, b.h
                break
    return None


def chain_stage(
    bars: dict[str, list[V2Bar]], d: int, v: float, tol: float, ref: int,
) -> tuple[int, str, float | None, dict[str, Any]]:
    """V2 stages: 0 waiting sweep, 1 swept/no reclaim, 2 reclaimed/wait first 5M retest, 3 passed."""
    b5 = bars["5m"]
    last = b5[-1]

    def edge(b: V2Bar) -> float:
        return b.l if d == 1 else b.h

    def reject(b: V2Bar) -> bool:
        return (b.c - v) * d > 0 and (b.c - b.o) * d > 0

    events: dict[str, Any] = {
        "sweep_time": None, "sweep_extreme": None, "reclaim_time": None,
        "reclaim_close": None, "retest_time": None, "retest_extreme": None,
        "tolerance": tol, "window_start": ref,
    }
    recent = [b for b in bars["15m"] if b.t > ref]
    waiting = "等扫前低" if d == 1 else "等扫前高"
    start_idx = next((i for i, b in enumerate(recent) if (edge(b) - v) * d < 0), None)
    if start_idx is None:
        return 0, waiting, None, events
    sweep = recent[start_idx]
    # One sweep episode runs from its first adverse wick through the reclaim
    # bar. Its extreme is the worst wick over the whole episode, not only the
    # last lower low. A subsequent touch of v must never reset first-retest
    # history and manufacture a new entry.
    back_idx = next((i for i in range(start_idx, len(recent)) if (recent[i].c - v) * d > 0), None)
    if back_idx is None:
        ext = min(edge(b) * d for b in recent[start_idx:]) * d
        events.update(sweep_time=sweep.t, sweep_extreme=ext)
        return 1, "15M未收回", ext, events
    episode = recent[start_idx:back_idx + 1]
    ext = min(edge(b) * d for b in episode) * d
    back = recent[back_idx]
    events.update(sweep_time=sweep.t, sweep_extreme=ext)
    events.update(reclaim_time=back.t, reclaim_close=back.c)
    if back.t - sweep.t > 15 * M:
        return 1, "收回过慢，放弃本次2B", ext, events
    if any((b.c - v) * d <= 0 for b in recent[back_idx + 1:]):
        return 1, "15M再次失守", ext, events
    if last.t <= back.t:
        return 2, "已收回，等独立5M复测", ext, events
    after = [b for b in b5 if b.t > back.t]
    if any((edge(b) - ext) * d <= 0 or (b.c - v) * d <= 0 for b in after):
        return 2, "复测破位，取消", ext, events
    for b in after:
        if abs(edge(b) - v) <= tol and reject(b):
            events.update(retest_time=b.t, retest_extreme=edge(b))
            if b.t != last.t:
                return 2, "首个复测已过，不追", ext, events
            return 3, "2B收回＋5M复测通过", ext, events
    return 2, "等5M回测收拒绝K", ext, events


def _stamp(value_ms: int) -> str:
    return datetime.fromtimestamp(value_ms / 1000.0, TZ).strftime("%m-%d %H:%M")


def radar_sequence_stage(
    frames: dict[str, list[Candle]], side: str, entry: float, tick: float,
    stop_distance: float, atr5: float,
) -> dict[str, Any]:
    """Apply the SAME V2 closed-bar sweep→15M reclaim→first 5M retest state
    machine to a radar candidate, using its own entry and risk distance."""
    bars: dict[str, list[V2Bar]] = {}
    for tf in ORDER:
        step = STEP_MINUTES[tf] * M
        bars[tf] = [V2Bar(c.close_time + 1, c.open, c.high, c.low, c.close, c.volume) for c in frames[tf]]
    ref = bars["15m"][-1].t - 30 * M
    d = 1 if side == "long" else -1
    tol = max(tick, min(0.25 * stop_distance, 0.35 * atr5))
    stage, msg, ext, events = chain_stage(bars, d, entry, tol, ref)
    return {"stage": stage, "message": msg, "extreme": ext, "events": events}


def _validate(frames: dict[str, list[Candle]], as_of_ms: int | None) -> tuple[list[str], dict[str, int], int, int]:
    errors: list[str] = []
    counts: dict[str, int] = {tf: len(frames.get(tf, [])) for tf in ORDER}
    for tf in ORDER:
        need = ADAPTED_MIN_BARS[tf]
        if counts[tf] < need:
            errors.append(f"{DISPLAY[tf]}仅{counts[tf]}根，低于适配最低{need}根")
    bars5 = frames.get("5m", [])
    if not bars5:
        return errors or ["5M无K线"], counts, 0, 0
    cut = ((as_of_ms if as_of_ms is not None else bars5[-1].close_time + 1) // (5 * M)) * 5 * M
    for tf in ORDER:
        step = STEP_MINUTES[tf] * M
        bars = frames.get(tf, [])
        prev_t: int | None = None
        for c in bars:
            t = c.close_time + 1
            if not all(math.isfinite(x) for x in (c.open, c.high, c.low, c.close, c.volume)):
                errors.append(f"{DISPLAY[tf]}存在非有限OHLCV")
                break
            if not (0 < c.low <= min(c.open, c.close) <= max(c.open, c.close) <= c.high and c.volume >= 0):
                errors.append(f"{DISPLAY[tf]}存在OHLC或成交量非法")
                break
            if t % step != 0:
                errors.append(f"{DISPLAY[tf]}收盘时刻未对齐周期")
                break
            if prev_t is not None and t - prev_t != step:
                errors.append(f"{DISPLAY[tf]}存在重复或断档")
                break
            prev_t = t
        if bars and bars[-1].close_time + 1 != cut // step * step:
            errors.append(f"{DISPLAY[tf]}末根不是当前已收盘K线")
    return errors, counts, cut, STEP_MINUTES["5m"] * M


def evaluate_tianci_v2(
    *,
    symbol: str,
    base: str,
    frames: dict[str, list[Candle]],
    funding_rate: float | None,
    as_of_ms: int | None = None,
    provider: str = "okx",
    round_entries: bool = False,
) -> dict[str, Any]:
    """Evaluate BTC/ETH with the saved V2 rules; never place orders or alerts.

    With ``round_entries=True`` candidate levels are first snapped to whole
    USDT (longs down, shorts up).  Scoring, chain-stage checks, triggers and
    the fixed V2 stop/target distances are then evaluated at those exact
    integer limit-order prices.  The default keeps the historical raw levels.
    """
    errors, counts, cut, _ = _validate(frames, as_of_ms)
    doc_min_disclosure = [
        f"用户最新指定{_window_text()}根已收盘K线；原始V2窗口为每周期120–200根。"
        "15M250/5M300高于原V2上限，按用户最新口径保留并称适配版，不宣称原基准完全复现。"
    ]
    result: dict[str, Any] = {
        "engine": "天赐交易体系·完整版1模式 V2规则复核（用户K线定制适配版）",
        "symbol": symbol, "base": base, "valid": not errors, "errors": errors,
        "cut_ms": cut, "reference_ms": None, "threshold": V2_THRESHOLD,
        "score_max": 100, "weights": dict(V2_WEIGHTS), "rules": {k: dict(v) for k, v in V2_RULES.items()},
        "closed_candle_counts": counts, "data_notes": doc_min_disclosure,
        "flow": {"funding_rate": funding_rate, "cvd_30m": None, "oi_change_30m": None},
        "flow_note": "V2原基准：OKX的OI增量与CVD不计分，缺失记0；雷达的跨合约资金代理只用于雷达评分，不混入V2分。",
        "live_guard": "未使用未收盘K线；仅闭合K线规则复核，实时失效检查由独立天赐V2监测负责。",
        "rows": [], "best": None, "qualified": False, "selected": None,
        "conclusion": "数据不足，观望（不伪造规则分）", "roles": [], "eight_steps": [],
    }
    if base not in V2_RULES:
        result["valid"] = False
        result["errors"] = ["V2固定点数只定义BTC/ETH"]
        result["data_errors"] = errors
        result["conclusion"] = "不适用：V2固定规则只覆盖BTC/ETH"
        return result
    if errors:
        return result

    delta_ok = provider.lower() == "binance"
    bars: dict[str, list[V2Bar]] = {}
    for tf in ORDER:
        step = STEP_MINUTES[tf] * M
        converted: list[V2Bar] = []
        for c in frames[tf]:
            delta = (2.0 * c.taker_buy_base - c.volume) if delta_ok else None
            converted.append(V2Bar(c.close_time + 1, c.open, c.high, c.low, c.close, c.volume, delta))
        bars[tf] = converted
    # The V2 display uses uppercase timeframe keys internally.
    st = {DISPLAY[tf]: _structure(bars[tf]) for tf in ORDER}
    big, hour, q, m = st["4H"], st["1H"], st["15M"], st["5M"]
    levels, atr, ref = _zones(bars)
    if round_entries:
        levels = integer_order_levels(levels)
        result["entry_rounding"] = (
            "整数挂单口径：做多支撑向下取整、做空压力向上取整；"
            "V2固定止损/止盈点数不变"
        )
    # Keep levels in JSON under simple direction names too.
    result["supports"] = [{"price": v, "tf": tf} for v, tf in levels[1]]
    result["resistances"] = [{"price": v, "tf": tf} for v, tf in levels[-1]]
    result["reference_ms"] = ref
    result["reference_cst"] = _stamp(ref)
    rule = V2_RULES[base]
    sl, t1, t2, tick = rule["sl"], rule["tp1"], rule["tp2"], rule["tick"]
    price = bars["5m"][-1].c
    tol = max(tick, min(0.25 * sl, 0.35 * m["atr"]))
    fstart, fend, flevels = _fib([b for b in bars["5m"] if b.t <= ref])
    result["fib"] = {
        "start": fstart, "end": fend,
        "levels": [{"ratio": r, "price": price_} for r, price_ in flevels],
    }
    # Strict V2 baseline: OKX contributes zero for OI increment and CVD.
    ds = [b.delta for b in bars["5m"][-6:]]
    cvd = sum(ds) if delta_ok and None not in ds else None
    oi = None  # original V2 does not score OI on OKX; omitted on Binance too in this audit layer
    fund = funding_rate if funding_rate is not None and math.isfinite(funding_rate) else None
    result["flow"] = {"funding_rate": fund, "cvd_30m": cvd, "oi_change_30m": oi,
                      "funding_available": fund is not None, "provider": provider}
    result["tolerance"] = tol
    resources = {d: _ob(bars["15m"], d) for d in (1, -1)}
    result["blocks"] = {"demand": list(resources[1]) if resources[1] else None,
                        "supply": list(resources[-1]) if resources[-1] else None}
    result["structures"] = {
        DISPLAY[tf]: {
            "swing": st[DISPLAY[tf]]["swing"], "desc": st[DISPLAY[tf]]["desc"],
            "trend": st[DISPLAY[tf]]["trend"], "align": st[DISPLAY[tf]]["align"],
            "ema20": st[DISPLAY[tf]]["fast"], "ema50": st[DISPLAY[tf]]["slow"],
            "macd_hist": st[DISPLAY[tf]]["macd"], "macd_slope": st[DISPLAY[tf]]["slope"],
            "volume_ratio": st[DISPLAY[tf]]["vol"], "atr": st[DISPLAY[tf]]["atr"],
        } for tf in ORDER
    }
    rows: list[dict[str, Any]] = []
    for d in (1, -1):
        for z in _pick_levels(levels[d], atr, sl):
            name = V2_NAMES[len(rows)]
            if z is None:
                rows.append({"name": name, "direction": d, "score": 0, "ok": False,
                             "why": ["无独立结构位"], "stage": 0, "msg": "无独立结构位"})
                continue
            v, tf = z
            stage, msg, ext, events = chain_stage(bars, d, v, tol, ref)
            stop, tp1, tp2 = [round(v + d * n, 8) for n in (-sl, t1, t2)]
            blockers = sorted([x for x, _ in levels[-d] if (x - v) * d > 0], key=lambda x: abs(x - v))
            blocker = next((x for x in blockers if abs(x - v) < t1 - tick / 2), None)
            block = resources[d]
            confluence = bool(block and block[0] - tol <= v <= block[1] + tol)
            fib_hits = [(r, x) for r, x in flevels if abs(x - v) <= tol]
            fibscore = max([0] + [10 if r in (0.618, 0.786) else 7 for r, x in fib_hits])
            vol_ok = m["vol"] >= 1.1
            cvd_ok = cvd is not None and cvd * d > 0
            oi_ok = oi is not None and oi > 0 and (price - bars["5m"][-7].c) * d > 0
            fund_ok = fund is not None and fund * d <= 0.0003
            score = [
                18 * (big["trend"] == d) + 7 * (big["align"] == d),
                8 * (hour["trend"] == d) + 6 * (q["trend"] == d or stage >= 2) + 6 * (m["trend"] == d or stage == 3),
                [0, 4, 9, 15][stage],
                4 * vol_ok + 4 * cvd_ok + 4 * oi_ok + 3 * fund_ok,
                5 * (m["slope"] * d > 0) + 5 * (q["slope"] * d > 0),
                fibscore, 3 * (stage >= 1) + 2 * (tf != "15m" or confluence),
            ]
            why: list[str] = []
            if big["trend"] != d or big["align"] != d:
                why.append("4H结构及EMA未同向")
            if hour["trend"] == -d and hour["align"] == -d:
                why.append("1H反向延续")
            if stage != 3:
                why.append(msg)
            if stage == 3 and events["sweep_time"] is not None:
                # The no-early-TP1 gate runs from the first sweep; later
                # touches of v cannot move the baseline forward.
                swept_at = events["sweep_time"]
                if any((b.h >= tp1 if d == 1 else b.l <= tp1) for b in bars["5m"] if b.t > swept_at):
                    why.append("复测前已触及TP1")
            if ext is not None and (ext - stop) * d < max(2 * tick, 0.1 * m["atr"]):
                why.append("止损包不住扫单极值")
            if abs(price - v) > sl * 0.25:
                why.append("偏离入场位")
            if blocker is not None:
                why.append("TP1前有结构位" + _fmt(blocker))
            if t1 / sl < 1.6 or t2 / sl < 2:
                why.append("盈亏比不足")
            if fund is not None and fund * d > 0.001:
                why.append("同向费率过高")
            if sum(score) < V2_THRESHOLD:
                why.append("评分不足")
            if atr <= 0 or m["atr"] <= 0 or not bars["5m"][-1].v or big["atr"] <= 0 or hour["atr"] <= 0 or q["atr"] <= 0:
                why.append("量价异常")
            rows.append({
                "name": name, "direction": d, "side": "long" if d == 1 else "short",
                "entry": v, "v": v, "tf": tf, "stop": stop, "tp1": tp1, "tp2": tp2,
                "score": sum(score), "parts": score,
                "score_parts": dict(zip(V2_WEIGHTS.keys(), score)),
                "stage": stage, "msg": msg, "ext": ext, "events": events,
                "ok": not why, "why": why, "distance_in_sl": abs(price - v) / sl,
                "confluence": confluence, "blocker": blocker, "fib_hits": [r for r, _ in fib_hits],
                "checks": {
                    "volume_ratio_ge_1_1": vol_ok, "cvd_30m_aligned": cvd_ok,
                    "oi_30m_aligned": oi_ok, "funding_ok": fund_ok,
                },
            })
    result["rows"] = rows
    result["price"] = price
    result["flow"]["cvd_note"] = "Binance单合约6根5M主动买量差" if delta_ok else "OKX缺失记0，不使用跨合约代理"
    best = max(rows, key=_rank)
    passed = [r for r in rows if r["ok"]]
    selected = max(passed, key=_rank) if passed else None
    result["best"] = best
    result["qualified"] = selected is not None
    result["selected"] = selected
    result["score"] = best["score"]
    result["stage"] = best["stage"]
    result["conclusion"] = (
        f"闭合K线通过全部V2硬条件：{selected['name']} {selected['entry']}；仍须实时守卫、费用和强平核验"
        if selected else "观望｜本轮没有通过全部V2硬条件的方案。"
    )
    count = lambda wanted: sum(x["trend"] == wanted for x in st.values())
    result["roles"] = [
        {"role": "Technical Analyst 技术分析", "view": f"4H {big['desc']} / 1H {hour['desc']} / 15M {q['desc']} / 5M {m['desc']}"},
        {"role": "Bull Researcher 多头研究", "view": f"{count(1)}个周期高低点抬高；5M买量差" + ("未知" if cvd is None else ("为正" if cvd > 0 else "非正")) + "；仍须通过时序及硬过滤"},
        {"role": "Bear Researcher 空头研究", "view": f"{count(-1)}个周期高低点降低；15M MACD柱" + ("回落" if q["slope"] < 0 else "未回落") + "；反证与多头同样保留"},
        {"role": "Trader 交易员", "view": f"最高候选 {best['name']}：阶段{best['stage']}（{best['msg']}），只等单点，不追价"},
        {"role": "Risk Manager 风控", "view": "；".join(dict.fromkeys(best["why"])) or "V2硬过滤通过；实时守卫/净R/强平未核验前不发执行指令"},
        {"role": "Portfolio Manager 决策", "view": "参与BTC/ETH全局择优" if selected else "不发单：没有合格候选"},
    ]
    direction = "顺势等" + ("多" if big["trend"] == 1 else "空") if big["trend"] and big["align"] == big["trend"] else "大周期未统一，观望"
    pool = [r for r in rows if "entry" in r and (not big["trend"] or r["direction"] == big["trend"])]
    watch = max(pool, key=_rank, default=None)
    steps: list[tuple[str, str]] = [
        ("大周期定基调", direction),
        ("周期传导", "1H " + hour["desc"]),
        ("周期背离", "4H与5M结构相反" if big["trend"] * m["trend"] < 0 else "未见明确反向结构"),
        ("跨周期验证", "4H与1H同向" if big["trend"] * hour["trend"] > 0 else "4H与1H未同向"),
        ("高周期压制或支撑", f"{watch['tf']} 拐点 {_fmt(watch['entry'])}" if watch else "缺少顺向参考"),
        ("低周期试突破", f"5M {m['desc']}，复测容差 {_fmt(tol)}"),
        ("周期共振", f"{count(big['trend'])}/4 结构同向" if big["trend"] else "没有明确基调"),
        ("时序确认链", watch["msg"] if watch else "等待结构"),
    ]
    result["eight_steps"] = steps
    result["direction_text"] = direction
    result["watch_entry"] = watch["entry"] if watch else None
    return result


def _rank(row: dict[str, Any]) -> tuple[bool, int, float]:
    return bool(row.get("ok")), int(row.get("score", 0)), -float(row.get("distance_in_sl", math.inf))


def _fmt(x: float | None) -> str:
    if x is None:
        return "—"
    return f"{x:.8f}".rstrip("0").rstrip(".")


def render_v2_panel(analyses: list[Any], meta: dict[str, Any]) -> list[str]:
    """Compact V2 verdict inserted ahead of the radar's own analysis."""
    items = [a.v2 for a in analyses if getattr(a, "v2", None)]
    if not items:
        return []
    lines = ["## 天赐交易体系 V2 · 独立规则复核（BTC / ETH）", ""]
    lines.append("> 该层独立于右侧/下方的雷达自定义评分。历史窗口遵循用户最新定制："
                 f"{_window_text()}根已收盘K线；原始V2每周期120–200根，15M250/5M300高于原上限，故称“适配版复核”。")
    lines.append("")
    for item in items:
        if not item.get("valid"):
            lines.append(f"- **{item['symbol']}：数据不足/不适用，观望。** " + "；".join(item.get("errors", [])))
            continue
        b = item["best"]
        passed = item.get("qualified")
        lines.append(f"- **{item['symbol']}：V2最高规则分 {b['score']}/100 · {b['name']}；"
                     f"{'闭合K线通过全部硬条件，待实时守卫' if passed else '观望，未通过全部硬条件'}。**")
        lines.append(f"  - V2阶段{best_stage(item)}；4H {item['structures']['4H']['desc']}，"
                     f"1H {item['structures']['1H']['desc']}，15M {item['structures']['15M']['desc']}，5M {item['structures']['5M']['desc']}。")
        lines.append("  - 淘汰/观察原因：" + ("；".join(dict.fromkeys(b.get("why", []))) or "无"))
        lines.append("  - " + item.get("conclusion", ""))
    lines.append("")
    return lines


def best_stage(item: dict[str, Any]) -> int:
    b = item.get("best") or {}
    return int(b.get("stage", 0))


def render_v2_report(analyses: list[Any], meta: dict[str, Any]) -> str:
    """Detailed read-only V2 report for the two BTC/ETH strict candidates."""
    items = [a.v2 for a in analyses if getattr(a, "v2", None)]
    lines: list[str] = [
        "# 天赐 · 完整版1模式 V2规则复核｜BTC＋ETH", "",
        f"**生成时间：** {meta.get('now_cst', '')}",
        "",
        "> 仅使用已收盘K线的只读研究；不是自动交易系统，不连接下单接口。"
        "此报告是雷达内置的V2独立复核层，实时未收盘守卫与推送由原天赐V2监测执行。",
        "",
        f"**数据窗口（用户最新明确指定）：** 4H最多{DEFAULT_LIMITS['4h']}根、1H最多{DEFAULT_LIMITS['1h']}根、15M最多{DEFAULT_LIMITS['15m']}根、5M最多{DEFAULT_LIMITS['5m']}根已收盘K线。",
        "原始V2要求每周期120–200根；本次15M250/5M300超出原上限，属于用户明确覆盖，故标记为“适配版”，不宣称原基准完全复现。",
        "",
    ]
    for item in items:
        s = item["symbol"]
        lines += [f"## {s} · 开单分析｜完整版1模式（V2规则复核）", ""]
        if not item.get("valid"):
            lines += ["**数据不足，无法给出有效的V2规则分，结论：观望。**", "", "；".join(item.get("errors", [])), ""]
            continue
        b = item["best"]
        st = item["structures"]
        lines += [
            f"**5M已收盘 {_fmt(item['price'])}**　｜　"
            f"{item['direction_text']}　｜　**"
            + ("闭合K线合格，仍需实时守卫" if item.get("qualified") else "观望") + "**",
            "",
            "### 一、当前判断",
            "",
            f"V2最高规则分 **{b['score']}/100**，候选 **{b['name']}**，阶段 **{b['stage']}**（{b['msg']}）。"
            + ("通过闭合K线硬条件。" if item.get("qualified") else "未通过全部V2硬条件，因此不构成执行单。"),
            "",
            "### 二、多周期结构",
            "",
            "|周期|裸K|趋势|EMA20 / 50|MACD柱 / 变化|量比|ATR14|",
            "|---|---|---|---:|---:|---:|---:|",
        ]
        for tf in ("4H", "1H", "15M", "5M"):
            q = st[tf]
            lines.append(f"|{tf}|{q['swing']}|{q['desc']}|{_fmt(q['ema20'])} / {_fmt(q['ema50'])}|"
                         f"{q['macd_hist']:.6g} / {q['macd_slope']:+.6g}|{q['volume_ratio']:.2f}×|{_fmt(q['atr'])}|")
        lines += ["", "### 三、八步确认表", "", "|确认项目|观察结果|", "|---|---|"]
        for label, value in item["eight_steps"]:
            lines.append(f"|{label}|{value}|")
        lines += ["", "### 四、关键位置、斐波那契与资金面", ""]
        ups = " · ".join(f"{_fmt(q['price'])} ({DISPLAY.get(q['tf'], q['tf']).upper()})" for q in item["resistances"][:5]) or "无"
        downs = " · ".join(f"{_fmt(q['price'])} ({DISPLAY.get(q['tf'], q['tf']).upper()})" for q in item["supports"][:5]) or "无"
        lines += [
            f"- 冻结时刻：{item['reference_cst']}（最后已收盘15M减30分钟）。",
            f"- 上方压力：{ups}",
            f"- 下方支撑：{downs}",
        ]
        fib = item["fib"]
        if fib["levels"]:
            lines.append(f"- 斐波那契波段：{_fmt(fib['start'])} → {_fmt(fib['end'])}；" + "；".join(f"{q['ratio']:.1%}={_fmt(q['price'])}" for q in fib["levels"]))
        else:
            lines.append("- 斐波那契：无完整波段，0分。")
        flow = item["flow"]
        lines += [
            f"- 30M CVD：{'缺失（V2记0）' if flow.get('cvd_30m') is None else format(flow['cvd_30m'], '+.2f')}；"
            f"30M OI增量：{'缺失（记0）' if flow.get('oi_change_30m') is None else format(flow['oi_change_30m'], '+.2%')}；"
            f"同来源Funding：{'缺失' if flow.get('funding_rate') is None else format(flow['funding_rate'] * 100, '+.4f') + '%'}。",
            "- 没有接入真实清算热力图；前高前低只称潜在流动性，不伪造清算簇。",
            "- 15M潜在需求/供给块（V2近似）："
            + ("需求 " + "–".join(_fmt(x) for x in item["blocks"]["demand"]) if item["blocks"].get("demand") else "需求 无")
            + "；" + ("供给 " + "–".join(_fmt(x) for x in item["blocks"]["supply"]) if item["blocks"].get("supply") else "供给 无"),
            "- V2评分只取本层独立计算，不使用雷达的定制七项分：",
        ]
        lines += [f"  {k} {v}/{V2_WEIGHTS[k]}" for k, v in b["score_parts"].items()]
        lines += ["", "### 五、四候选比较（V2固定点数）", "",
                  "|候选|方向|入场|止损|TP1 / 涨跌幅|TP2 / 涨跌幅|规则分|阶段与淘汰原因|",
                  "|---|---|---:|---:|---:|---:|---:|---|"]
        rule = V2_RULES[item["base"]]
        for r in item["rows"]:
            if "entry" not in r:
                lines.append(f"|{r['name']}|{'多' if r['direction']==1 else '空'}|—|—|—|—|0|无独立结构位|")
                continue
            v = r["entry"]
            reasons = "、".join(dict.fromkeys([r["msg"]] + r["why"]))
            lines.append(f"|{r['name']}|{'多' if r['direction']==1 else '空'}|{_fmt(v)}|{_fmt(r['stop'])}|"
                         f"{_fmt(r['tp1'])} / {rule['tp1']/v:.2%}|{_fmt(r['tp2'])} / {rule['tp2']/v:.2%}|{r['score']}|{reasons}|")
        lines += ["", f"固定风险点数：SL {rule['sl']} / TP1 {rule['tp1']} / TP2 {rule['tp2']} USDT；"
                      f"毛R1=1:{rule['tp1']/rule['sl']:.2f}，毛R2=1:{rule['tp2']/rule['sl']:.2f}。未扣手续费、资金费及滑点。", ""]
        lines += ["### 六、TradingAgents 六角色（规则式汇总，非独立LLM投票）", "", "|角色|结论|", "|---|---|"]
        for r in item["roles"]:
            lines.append(f"|{r['role']}|{str(r['view']).replace('|', '/')}|")
        lines += ["", "### 七、这个币的结论", "", f"**{item['conclusion']}**", ""]
    tianci = meta.get("tianci_v2", {})
    g = tianci.get("global", {})
    lines += ["## 八、BTC＋ETH全局最终结论", "", "**" + g.get("conclusion", "观望｜本轮没有通过全部V2硬条件的方案。") + "**", ""]
    if g.get("selected_symbol"):
        lines += ["仅作闭合K线复核；最短剩余有效期、未收盘守卫、总费用、净R、保证金和强平风险尚未在本层核验，不能当作已触发实盘信号。", ""]
    lines += ["规则分不是胜率，也不保证收益。原V2自定义硬风控和风险参数仍以档案原文为准。", ""]
    return "\n".join(lines)
