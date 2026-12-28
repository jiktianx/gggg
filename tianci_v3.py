#!/usr/bin/env python3
"""Tianci V3 independent strict review layer (read-only, stdlib only).

This module is a wrapper around the authoritative V2 evaluator already shipped
in ``crypto-radar-lab/crypto_radar/v2.py``.  It does NOT invent a second V2
scoring model:

* only a fully qualified, stage-3 V2 ``selected`` row may enter an alert;
* the original V2 fixed-point BTC/ETH rules and two targets are preserved;
* rejected candidates remain visible as an observation-only layer;
* a 5-minute cut older than 150 seconds can never issue an alert;
* pending-plan state uses direction-aware invalidations and refuses to guess
  the sequence inside an ambiguous same-bar entry/stop or entry/target event.

No account API, order endpoint, Telegram call or GitHub write exists here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
M5 = 5 * 60_000
FRESHNESS_LIMIT_MS = 150_000
PLAN_TTL_MS = 15 * 60_000
FUNDING_MAX_AGE_MS = 3 * 60_000
CST = timezone(timedelta(hours=8))
SYMBOLS = {"BTCUSDT": "BTC", "ETHUSDT": "ETH"}
SCHEMA = "tianci-v3-independent/1.0"


def _locate_lab() -> Path:
    """Find the sibling crypto-radar-lab which owns the frozen V2 evaluator."""
    candidates: list[Path] = []
    if os.environ.get("TIANCI_LAB_DIR"):
        candidates.append(Path(os.environ["TIANCI_LAB_DIR"]).expanduser())
    candidates += [
        HERE,
        HERE.parents[1] / "crypto-radar-lab",
        HERE.parent / "crypto-radar-lab",
        Path.cwd() / "crypto-radar-lab",
    ]
    for candidate in candidates:
        if (candidate / "crypto_radar" / "v2.py").is_file():
            return candidate.resolve()
    raise RuntimeError(
        "找不到 crypto-radar-lab（需要其 crypto_radar/v2.py）；"
        "可通过 TIANCI_LAB_DIR 指定工程根目录。"
    )


LAB_DIR = _locate_lab()
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

from crypto_radar.exchange import (  # noqa: E402
    DEFAULT_LIMITS,
    TIMEFRAMES,
    BinanceFutures,
    OKXFutures,
    fetch_symbol_frames,
)
from crypto_radar.v2 import (  # noqa: E402
    V2_RULES,
    V2_THRESHOLD,
    evaluate_tianci_v2,
)
from crypto_radar.notify import send_telegram  # noqa: E402


def iso_cst(ms: int | None) -> str:
    if ms is None:
        return "—"
    return datetime.fromtimestamp(ms / 1000.0, timezone.utc).astimezone(CST).strftime(
        "%Y-%m-%d %H:%M:%S UTC+8"
    )


def _finite(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


@dataclass
class PendingPlan:
    """A qualified strict-V2 plan before its entry is filled."""

    symbol: str
    base: str
    name: str
    direction: int  # +1 long, -1 short
    entry: float
    stop: float
    tp1: float
    tp2: float
    sweep_extreme: float | None
    created_at_ms: int
    expires_at_ms: int
    score: int
    events: dict[str, Any] = field(default_factory=dict)
    source: str = "tianci_v2_strict"

    @property
    def side(self) -> str:
        return "long" if self.direction == 1 else "short"

    @property
    def plan_id(self) -> str:
        """Stable id a downstream dispatcher can use for idempotent dedupe."""
        raw = "|".join(
            [
                self.symbol,
                str(self.direction),
                format(self.entry, ".12g"),
                format(self.stop, ".12g"),
                format(self.tp1, ".12g"),
                format(self.tp2, ".12g"),
                str(self.created_at_ms),
            ]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.update(
            {
                "side": self.side,
                "plan_id": self.plan_id,
                "created_at_cst": iso_cst(self.created_at_ms),
                "expires_at_cst": iso_cst(self.expires_at_ms),
            }
        )
        return data


def plan_from_result(result: dict[str, Any]) -> PendingPlan | None:
    """Only a valid, globally eligible, stage-3 ``selected`` can become a plan.

    ``best``/``rows`` are observations.  Using them here would recreate the old
    bug where a rejected top-scoring row was still sent as an alert.
    """
    if not result.get("valid") or result.get("qualified") is not True:
        return None
    row = result.get("selected")
    if not isinstance(row, dict) or row.get("ok") is not True:
        return None
    try:
        if int(row.get("stage", -1)) != 3:
            return None
        direction = int(row["direction"])
        if direction not in (-1, 1):
            return None
        values = [_finite(row[k]) for k in ("entry", "stop", "tp1", "tp2")]
        if any(v is None for v in values):
            return None
        entry, stop, tp1, tp2 = (float(v) for v in values)  # type: ignore[arg-type]
        created = int(result["cut_ms"])
        score = int(row.get("score") or 0)
        ext = _finite(row.get("ext")) if row.get("ext") is not None else None
    except (KeyError, TypeError, ValueError):
        return None
    return PendingPlan(
        symbol=str(result.get("symbol")),
        base=str(result.get("base")),
        name=str(row.get("name")),
        direction=direction,
        entry=entry,
        stop=stop,
        tp1=tp1,
        tp2=tp2,
        sweep_extreme=ext,
        created_at_ms=created,
        expires_at_ms=created + PLAN_TTL_MS,
        score=score,
        events=dict(row.get("events") or {}),
    )


def assess_freshness(
    results: list[dict[str, Any]],
    decision_ms: int,
    limit_ms: int = FRESHNESS_LIMIT_MS,
) -> dict[str, Any]:
    """Check the original V2 150-second push-freshness rule.

    A signal whose 5-minute boundary is older than 150s is never back-filled.
    Crossing a new 5-minute boundary requires a fresh scan instead.
    """
    out: dict[str, Any] = {
        "ok": False,
        "limit_ms": int(limit_ms),
        "decision_ms": int(decision_ms),
        "decision_cst": iso_cst(int(decision_ms)),
        "cut_ms": None,
        "age_ms": None,
        "retry_required": True,
        "reason": "无评估结果",
    }
    if not results:
        return out
    cuts: set[int] = set()
    for result in results:
        cut = result.get("cut_ms")
        if not isinstance(cut, int):
            out["reason"] = "存在缺少 cut_ms 的结果"
            return out
        cuts.add(cut)
    if len(cuts) != 1:
        out["reason"] = "多个结果不在同一个5M收盘边界"
        return out
    cut = next(iter(cuts))
    age = int(decision_ms) - cut
    out.update({"cut_ms": cut, "cut_cst": iso_cst(cut), "age_ms": age})
    if age < 0:
        out["reason"] = "决策时间早于5M收盘边界，数据不合法"
    elif age <= limit_ms:
        out.update({"ok": True, "retry_required": False, "reason": "数据新鲜，允许进入提醒队列"})
    elif age < M5:
        out["retry_required"] = False
        out["reason"] = f"距5M收盘 {age / 1000:.1f}s > {limit_ms / 1000:.0f}s，不补发旧信号"
    else:
        out["reason"] = "已跨越5M收盘边界，本轮作废，需要重新扫描"
    return out


def _distance_in_sl(result: dict[str, Any]) -> float:
    best = result.get("best") or {}
    value = _finite(best.get("distance_in_sl"))
    return value if value is not None else math.inf


def build_alert_payload(
    results: list[dict[str, Any]],
    decision_ms: int,
    freshness_limit_ms: int = FRESHNESS_LIMIT_MS,
) -> dict[str, Any]:
    """Return the globally unique *qualified-only* alert queue."""
    freshness = assess_freshness(results, decision_ms, freshness_limit_ms)
    qualified: list[tuple[PendingPlan, dict[str, Any]]] = []
    suppressed: list[dict[str, Any]] = []
    for result in results:
        plan = plan_from_result(result)
        if plan is not None:
            qualified.append((plan, result))
            continue
        best = result.get("best") or {}
        suppressed.append(
            {
                "symbol": result.get("symbol"),
                "best_score": best.get("score"),
                "best_name": best.get("name"),
                "stage": best.get("stage"),
                "reason": "未通过全部V2硬条件，只进入观察层，不进入提醒队列",
            }
        )
    qualified.sort(
        key=lambda item: (-item[0].score, _distance_in_sl(item[1]), item[0].symbol)
    )
    qualified_dicts: list[dict[str, Any]] = []
    for plan, result in qualified:
        item = plan.to_dict()
        dist = _finite((result.get("best") or {}).get("distance_in_sl"))
        item["distance_in_sl"] = dist
        qualified_dicts.append(item)

    if not freshness["ok"]:
        action = "WAIT"
        reason = freshness["reason"]
    elif not any(result.get("valid") for result in results):
        action = "WAIT"
        reason = "本轮没有有效行情结果；只记录数据错误，不发布提醒"
    elif not qualified_dicts:
        action = "WAIT"
        reason = "本轮没有通过全部V2硬条件的方案；观察层保留但不进入提醒队列"
    else:
        action = "ALERT"
        reason = "全局唯一：通过全部V2硬条件，且数据仍在150秒时效内"

    return {
        "action": action,
        "reason": reason,
        "freshness": freshness,
        "plans": qualified_dicts[:1] if action == "ALERT" else [],
        "qualified_plans": qualified_dicts,
        "suppressed_other_qualified": qualified_dicts[1:],
        "suppressed": suppressed,
        "stats": {
            "qualified_symbols": len(qualified_dicts),
            "observation_only_symbols": len(suppressed),
        },
    }


def _fresh_funding(rate: Any, ts: Any, now_ms: int) -> tuple[float | None, str]:
    value = _finite(rate)
    stamp = _finite(ts)
    if value is None:
        return None, "缺失或非有限"
    if stamp is None or stamp <= 0:
        return None, "缺少可用时间戳"
    age = int(now_ms) - int(stamp)
    if abs(age) > FUNDING_MAX_AGE_MS:
        return None, f"过期或时间超前（{age / 1000:.0f}s）"
    return value, f"as_of={iso_cst(int(stamp))}"


def fetch_funding(
    client: Any,
    symbols: list[str],
    now_ms: int,
    venue: str,
) -> tuple[dict[str, float | None], dict[str, dict[str, Any]]]:
    """Fetch fresh funding for both venues, with explicit availability detail.

    The original V2 workflow fetches OKX funding too.  The baseline evaluator
    accepts ``None`` for missing funding and scores it as zero, so silently
    dropping OKX funding would understate OKX by the 3-point funding bucket.
    """
    values: dict[str, float | None] = {s: None for s in symbols}
    details: dict[str, dict[str, Any]] = {
        s: {"available": False, "value": None, "raw_value": None, "as_of_ms": None, "note": "未取到"}
        for s in symbols
    }

    if venue == "binance":
        try:
            feed = client.premium_index()
        except Exception as exc:  # noqa: BLE001 - keep scan alive, label missing
            for symbol in symbols:
                details[symbol].update({"note": f"premium_index失败: {type(exc).__name__}: {exc}"})
            return values, details
        for symbol in symbols:
            item = feed.get(symbol) or {}
            rate = item.get("lastFundingRate")
            stamp = item.get("time")
            value, note = _fresh_funding(rate, stamp, now_ms)
            values[symbol] = value
            details[symbol].update(
                {
                    "available": value is not None,
                    "value": value,
                    "raw_value": _finite(rate),
                    "as_of_ms": int(stamp) if _finite(stamp) is not None else None,
                    "source": "Binance /fapi/v1/premiumIndex.lastFundingRate",
                    "note": note,
                }
            )
        return values, details

    if venue == "okx":
        mapping = getattr(client, "_symbol_to_inst", {}) or {}
        for symbol in symbols:
            inst = mapping.get(symbol) or symbol.replace("USDT", "-USDT-SWAP")
            try:
                rows = client._get("/public/funding-rate", {"instId": inst})  # public GET only
                row = (rows or [{}])[0]
                rate = row.get("fundingRate")
                stamp = row.get("ts")
                value, note = _fresh_funding(rate, stamp, now_ms)
            except Exception as exc:  # noqa: BLE001
                row = {}
                rate = None
                stamp = None
                value, note = None, f"funding-rate失败: {type(exc).__name__}: {exc}"
            values[symbol] = value
            details[symbol].update(
                {
                    "available": value is not None,
                    "value": value,
                    "raw_value": _finite(rate),
                    "as_of_ms": int(stamp) if _finite(stamp) is not None else None,
                    "source": "OKX /public/funding-rate.fundingRate",
                    "note": note,
                }
            )
        return values, details

    for symbol in symbols:
        details[symbol]["note"] = f"不支持的行情源: {venue}"
    return values, details


def _entry_touched(direction: int, high: float, low: float, entry: float) -> bool:
    return low <= entry if direction == 1 else high >= entry


def _pending_invalidation_hits(
    direction: int,
    high: float,
    low: float,
    stop: float,
    tp1: float,
    sweep_extreme: float | None,
) -> list[str]:
    """Direction-aware invalidations for a plan that has not filled yet.

    The old V2 workflow compared a long's stop with the bar high and a short's
    stop with the bar low.  Those conditions are almost always true before a
    retest and cancel ordinary pending plans.  This helper uses the correct
    adverse-side comparison for each direction.
    """
    hits: list[str] = []
    if sweep_extreme is not None and (
        (direction == 1 and low <= sweep_extreme)
        or (direction == -1 and high >= sweep_extreme)
    ):
        hits.append("再触扫单极值")
    if (direction == 1 and high >= tp1) or (direction == -1 and low <= tp1):
        hits.append("未成交先触TP1")
    if (direction == 1 and low <= stop) or (direction == -1 and high >= stop):
        hits.append("未成交先触止损")
    return hits


def _position_hits(
    direction: int,
    high: float,
    low: float,
    stop: float,
    tp1: float,
    tp2: float,
) -> dict[str, bool]:
    return {
        "stop": (low <= stop) if direction == 1 else (high >= stop),
        "tp1": (high >= tp1) if direction == 1 else (low <= tp1),
        "tp2": (high >= tp2) if direction == 1 else (low <= tp2),
    }


def pending_plan_state(
    plan: PendingPlan,
    bars5: list[Any],
    quote: tuple[float, float, float] | None = None,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Replay the pending-plan lifecycle from closed 5M bars.

    Statuses:
      WATCHING / CANCELLED / EXPIRED / ENTRY_TOUCHED / TP1_HIT / TP2_HIT /
      STOPPED / AMBIGUOUS.

    A bar touching entry and invalidation/target is AMBIGUOUS because OHLC
    cannot establish whether the entry or the other event occurred first.
    Such a bar is never counted as a clean fill, TP, or stop.
    """
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    direction = plan.direction
    after = sorted(
        (
            bar
            for bar in bars5
            if getattr(bar, "open_time", 0) >= plan.created_at_ms
            and getattr(bar, "close_time", 0) < now
        ),
        key=lambda bar: bar.open_time,
    )
    filled = False
    fill_time: int | None = None
    for bar in after:
        if bar.open_time >= plan.expires_at_ms and not filled:
            return {"status": "EXPIRED", "reason": "超过15分钟未触发", "time_ms": bar.open_time}
        high, low = float(bar.high), float(bar.low)
        if not filled:
            hit_entry = _entry_touched(direction, high, low, plan.entry)
            bad = _pending_invalidation_hits(
                direction, high, low, plan.stop, plan.tp1, plan.sweep_extreme
            )
            if hit_entry and bad:
                return {
                    "status": "AMBIGUOUS",
                    "reason": "同根5M同时触及入场与失效条件（" + "、".join(bad) + "），OHLC无法确认先后",
                    "time_ms": bar.open_time,
                    "ambiguous": ["entry", *bad],
                }
            if bad:
                return {"status": "CANCELLED", "reason": "；".join(bad), "time_ms": bar.open_time}
            if hit_entry:
                filled = True
                fill_time = bar.open_time
                hits = _position_hits(direction, high, low, plan.stop, plan.tp1, plan.tp2)
                targets = [name for name in ("tp1", "tp2") if hits[name]]
                if hits["stop"] and targets:
                    return {
                        "status": "AMBIGUOUS",
                        "reason": "同根5M既触及入场又触及止损和目标，OHLC无法确认成交后的先后",
                        "time_ms": bar.open_time,
                        "fill_time_ms": fill_time,
                        "ambiguous": ["entry", "stop", *targets],
                    }
                if targets and not hits["stop"]:
                    # The target could have printed before the limit entry filled.
                    return {
                        "status": "AMBIGUOUS",
                        "reason": "同根5M触及入场与目标，OHLC无法确认目标是在成交之前还是之后",
                        "time_ms": bar.open_time,
                        "fill_time_ms": fill_time,
                        "ambiguous": ["entry", *targets],
                    }
                if hits["stop"]:
                    return {
                        "status": "STOPPED",
                        "reason": "同根触及入场与止损；仅作触及标记，无法确认先后",
                        "time_ms": bar.open_time,
                        "fill_time_ms": fill_time,
                    }
                continue
        else:
            hits = _position_hits(direction, high, low, plan.stop, plan.tp1, plan.tp2)
            targets = [name for name in ("tp1", "tp2") if hits[name]]
            if hits["stop"] and targets:
                return {
                    "status": "AMBIGUOUS",
                    "reason": "同根5M既触及止损又触及目标，OHLC无法确认先后",
                    "time_ms": bar.open_time,
                    "fill_time_ms": fill_time,
                    "ambiguous": ["stop", *targets],
                }
            if hits["stop"]:
                return {"status": "STOPPED", "reason": "触及止损", "time_ms": bar.open_time, "fill_time_ms": fill_time}
            if hits["tp1"] or hits["tp2"]:
                return {
                    "status": "TP2_HIT" if hits["tp2"] else "TP1_HIT",
                    "reason": "触及目标（该函数只报告首次目标事件）",
                    "time_ms": bar.open_time,
                    "fill_time_ms": fill_time,
                }
    if filled:
        return {"status": "ENTRY_TOUCHED", "reason": "已触及入场，尚未触及目标或止损", "fill_time_ms": fill_time}
    if now >= plan.expires_at_ms:
        return {"status": "EXPIRED", "reason": "超过15分钟未触发", "time_ms": plan.expires_at_ms}
    if quote is not None:
        high, low = float(quote[0]), float(quote[1])
        hit_entry = _entry_touched(direction, high, low, plan.entry)
        bad = _pending_invalidation_hits(
            direction, high, low, plan.stop, plan.tp1, plan.sweep_extreme
        )
        if hit_entry and bad:
            return {"status": "AMBIGUOUS", "reason": "未收盘报价同时触及入场与失效条件，无法确认顺序", "time_ms": now}
        if bad:
            return {"status": "CANCELLED", "reason": "未收盘报价触发：" + "；".join(bad), "time_ms": now}
        if hit_entry:
            return {"status": "ENTRY_TOUCHED", "reason": "未收盘报价触及入场（未确认成交/后续）", "time_ms": now}
    return {"status": "WATCHING", "reason": "等待入场触达或失效", "time_ms": now}


def _error_result(symbol: str, base: str, cut_ms: int, message: str) -> dict[str, Any]:
    return {
        "engine": "天赐交易体系·完整版1模式 V2规则复核（用户K线定制适配版）",
        "symbol": symbol,
        "base": base,
        "valid": False,
        "errors": [message],
        "cut_ms": cut_ms,
        "closed_candle_counts": {},
        "rows": [],
        "best": None,
        "qualified": False,
        "selected": None,
        "conclusion": "数据错误，观望（不伪造规则分）",
    }


def _scan_venue(
    venue: str,
    symbols: list[str],
    client: Any,
    clock: Callable[[], float],
) -> dict[str, Any]:
    started_ms = int(client.server_time())
    t0 = float(clock())
    frames: dict[str, dict[str, list[Any]]] = {}
    fetch_errors: dict[str, str] = {}
    if venue == "okx":
        try:
            # OKX maps BTCUSDT/ETHUSDT to -USDT-SWAP instIds here.  Skip this
            # and every klines call raises "Unknown OKX swap symbol".
            client.exchange_info()
        except Exception as exc:  # noqa: BLE001
            for symbol in symbols:
                fetch_errors[symbol] = f"exchange_info失败: {type(exc).__name__}: {exc}"
    if not fetch_errors:
        for symbol in symbols:
            try:
                frames[symbol] = fetch_symbol_frames(client, symbol, started_ms, limit=DEFAULT_LIMITS)
            except Exception as exc:  # noqa: BLE001 - per-symbol failure is reported
                fetch_errors[symbol] = f"{type(exc).__name__}: {exc}"
    funding, funding_details = fetch_funding(client, symbols, started_ms, venue)
    results: list[dict[str, Any]] = []
    for symbol in symbols:
        if symbol in fetch_errors:
            cut = (started_ms // M5) * M5
            results.append(_error_result(symbol, SYMBOLS[symbol], cut, fetch_errors[symbol]))
            continue
        try:
            result = evaluate_tianci_v2(
                symbol=symbol,
                base=SYMBOLS[symbol],
                frames=frames[symbol],
                funding_rate=funding.get(symbol),
                as_of_ms=started_ms,
                provider=venue,
                round_entries=True,
            )
        except Exception as exc:  # noqa: BLE001
            cut = (started_ms // M5) * M5
            results.append(_error_result(symbol, SYMBOLS[symbol], cut, f"{type(exc).__name__}: {exc}"))
            continue
        plan = plan_from_result(result)
        if plan is not None:
            result["pending_state"] = pending_plan_state(
                plan, frames[symbol].get("5m", []), now_ms=started_ms
            )
        results.append(result)

    # Read the clock again after all network work.  A slow fetch must not be
    # judged fresh using the timestamp captured before requests started.
    decision_ms = started_ms + int(max(0.0, float(clock()) - t0) * 1000.0)
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "version": "3.1.0",
        "generated_at_ms": decision_ms,
        "generated_at_cst": iso_cst(decision_ms),
        "scan_started_ms": started_ms,
        "scan_started_cst": iso_cst(started_ms),
        "exchange": venue,
        "read_only": True,
        "order_execution": False,
        "push_sent": False,
        "symbols": symbols,
        "v2_threshold": V2_THRESHOLD,
        "v2_rules": {k: dict(v) for k, v in V2_RULES.items()},
        "limits": dict(DEFAULT_LIMITS),
        "funding": funding_details,
        "freshness": assess_freshness(results, decision_ms),
        "results": results,
        "fallback_notes": [],
    }
    payload["alert_payload"] = build_alert_payload(results, decision_ms)
    return payload


def _normalise_symbols(symbols: list[str] | None) -> list[str]:
    selected = [s.strip().upper() for s in (symbols or ["BTCUSDT", "ETHUSDT"]) if s.strip()]
    unknown = [s for s in selected if s not in SYMBOLS]
    if unknown:
        raise ValueError("严格V2只覆盖 BTCUSDT/ETHUSDT，不支持: " + ", ".join(unknown))
    if not selected:
        raise ValueError("至少需要一个标的")
    return selected


def scan(
    exchange: str = "auto",
    symbols: list[str] | None = None,
    output_dir: Path | None = None,
    client: Any | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Read-only closed-candle scan; never sends an order or Telegram."""
    symbols = _normalise_symbols(symbols)
    notes: list[str] = []
    if client is not None:
        venue = exchange if exchange in ("binance", "okx") else "custom"
        payload = _scan_venue(venue, symbols, client, clock)
    elif exchange == "auto":
        payload = None
        for venue in ("binance", "okx"):
            try:
                candidate = _scan_venue(venue, symbols, (BinanceFutures() if venue == "binance" else OKXFutures()), clock)
            except Exception as exc:  # noqa: BLE001
                notes.append(f"{venue}: {type(exc).__name__}: {exc}")
                continue
            if any(r.get("valid") for r in candidate["results"]):
                payload = candidate
                break
            notes.append(f"{venue}: 无有效结果; {candidate['alert_payload'].get('reason')}")
        if payload is None:
            raise RuntimeError("所有行情源均失败: " + " | ".join(notes))
        payload["fallback_notes"] = notes
    elif exchange in ("binance", "okx"):
        payload = _scan_venue(exchange, symbols, (BinanceFutures() if exchange == "binance" else OKXFutures()), clock)
    else:
        raise ValueError("exchange must be auto, binance or okx")

    # The scan's decision timestamp is authoritative for both age and report.
    payload["freshness"] = assess_freshness(payload["results"], payload["generated_at_ms"])
    payload["alert_payload"]["freshness"] = payload["freshness"]
    if output_dir is not None:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "v3_latest.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (output_dir / "v3_latest.md").write_text(render_report(payload), encoding="utf-8")
    return payload


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return format(float(value), ".8f").rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(value)


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _move_pct(entry: Any, price: Any) -> str:
    e, p = _finite(entry), _finite(price)
    if e is None or p is None or p == 0:
        return "—"
    return f"{(e / p - 1) * 100:+.2f}%"


def _full_strict_message(payload: dict[str, Any], alert_mode: bool) -> str:
    """Full V2-style point/location card; keeps levels, triggers and invalidation."""
    alert = payload.get("alert_payload") or {}
    freshness = payload.get("freshness") or {}
    results = payload.get("results") or []
    age_s = freshness.get("age_ms")
    age_text = f"{age_s / 1000:.1f}s" if age_s is not None else "—"
    is_alert = bool(alert_mode and alert.get("action") == "ALERT" and alert.get("plans"))
    if is_alert:
        chosen = alert["plans"][0]
        header = "天赐 V3｜V2严格层通过（全局唯一）"
        verdict = (
            f"严格层通过：{chosen['symbol']} · {chosen['name']} · "
            f"{'做多' if chosen['direction'] == 1 else '做空'}｜{chosen['score']}/100｜计划ID：{chosen['plan_id']}"
        )
    else:
        header = "天赐 V3｜开单分析·完整版1模式（V2严格层）"
        verdict = f"严格层结论：观望｜{alert.get('reason', '—')}"
    lines = [
        header,
        f"5M收盘 {freshness.get('cut_cst', '—')}｜行情源 {payload.get('exchange')}｜年龄 {age_text}｜门槛 {V2_THRESHOLD}/100",
        verdict,
    ]
    if any(result.get("entry_rounding") for result in results if isinstance(result, dict)):
        lines.append("点位口径：入场取整数挂单（做多向下、做空向上），止损/止盈按V2固定点数。")
    if not is_alert and not freshness.get("ok"):
        age_ms = _finite(freshness.get("age_ms"))
        if age_ms is not None and 0 <= age_ms < M5:
            lines.append("说明：本条为最新5M收盘观察更新（不在150秒告警时效内，不触发新开单信号）。")
    if alert.get("qualified_plans") and not freshness.get("ok") and not is_alert:
        for p in alert["qualified_plans"]:
            lines.append(f"过期未发（仍列观察）：{p['symbol']} {p['name']} {p['score']}分")
    lines.append("")

    for result in results:
        symbol = result.get("symbol", "—")
        lines.append(f"【{symbol}｜5M收盘 {_fmt(result.get('price'))}】")
        if not result.get("valid"):
            err = "；".join(result.get("errors") or ["未知数据错误"])
            lines += ["数据无效：" + err[:180], ""]
            continue
        structures = result.get("structures") or {}
        desc = "｜".join(
            f"{tf} {structures.get(tf, {}).get('desc', '—')}" for tf in ("4H", "1H", "15M", "5M")
        )
        lines.append("多周期：" + desc)
        sup = " / ".join(_fmt(x.get("price")) for x in (result.get("supports") or [])[:3]) or "—"
        res = " / ".join(_fmt(x.get("price")) for x in (result.get("resistances") or [])[:3]) or "—"
        lines.append(f"关键位置：支撑 {sup}｜压力 {res}")
        best = result.get("best") or {}
        rows = result.get("rows") or []
        score_prefix = "最高V2分" if is_alert else "★四单中相对最高分（未过门槛，无方向含义）"
        lines.append(
            f"{score_prefix}：{best.get('score', '—')}/100 {best.get('name', '—')}"
            f"（{'多' if best.get('direction') == 1 else '空'}）｜阶段{best.get('stage', '—')} {best.get('msg', '—')}"
        )
        if not is_alert:
            lines.append("多空说明：四单同时含多空候选；最高分只是本轮相对排序，不是方向判断。")
            lines.append("★仅表示四单内相对最高分，不代表方向或通过硬门槛。")
        lines.append("四单单点（仅观察，不是同时下单）：")
        for i, row in enumerate(rows, 1):
            if "entry" not in row:
                lines.append(f"{i}. {row.get('name', '—')}：无独立结构位｜{row.get('score', 0)}分")
                continue
            star = "★" if row is best else ""
            lines.append(
                f"{i}. {star}{row.get('name', '—')}（{'多' if row.get('direction') == 1 else '空'}）"
                f"入场{_fmt(row.get('entry'))}（距现价{_move_pct(row.get('entry'), result.get('price'))}）"
                f"｜止损{_fmt(row.get('stop'))}｜TP1 {_fmt(row.get('tp1'))}｜TP2 {_fmt(row.get('tp2'))}"
                f"｜{row.get('score', 0)}分｜阶段{row.get('stage', 0)} {row.get('msg', '')}"
            )
        if is_alert and "entry" in best:
            entry = best.get("entry")
            d = best.get("direction")
            stop = best.get("stop")
            tp1 = best.get("tp1")
            tp2 = best.get("tp2")
            try:
                rr1 = abs(float(tp1) - float(entry)) / abs(float(entry) - float(stop))
                rr2 = abs(float(tp2) - float(entry)) / abs(float(entry) - float(stop))
                rr_text = f"TP1毛R1=1:{rr1:.2f}｜TP2毛R2=1:{rr2:.2f}"
            except (TypeError, ValueError, ZeroDivisionError):
                rr_text = ""
            lines.append(
                f"★当前最高观察：{best.get('name')}｜单点入场{_fmt(entry)}｜止损{_fmt(stop)}"
                f"｜TP1 {_fmt(tp1)}｜TP2 {_fmt(tp2)}｜距现价{_move_pct(entry, result.get('price'))}"
            )
            if rr_text:
                lines.append(rr_text + "（毛额，未计手续费/滑点/资金费）")
            ext = _finite(best.get("ext"))
            if best.get("stage") == 3:
                trigger = "时序已走完：清扫→15M收回→独立5M首次复测拒绝"
            else:
                trigger = f"当前“{best.get('msg', '—')}”；需走完 扫关键位→15M收回→独立5M首次复测拒绝"
            lines.append("触发：" + trigger)
            lose = "跌破或等于" if d == 1 else "突破或等于"
            ext_text = f"，或再触扫单极值 {_fmt(ext)}" if ext is not None else ""
            lines.append(f"失效：15M收盘{lose} {_fmt(entry)}{ext_text}，或未成交先触TP1/预设止损；取消计划，不反手。")
            why = list(dict.fromkeys(best.get("why") or []))
            lines.append("未通过：" + ("、".join(why) if why else "无（通过全部硬条件）"))
        lines.append("")

    lines.append("仅V2严格规则复核，不是下单指令，不构成投资建议。")
    return "\n".join(lines)[:4090]


def build_brief_message(payload: dict[str, Any]) -> str:
    """V2-style full point/location brief, used for periodic non-alert pushes."""
    return _full_strict_message(payload, alert_mode=False)


def build_alert_message(payload: dict[str, Any]) -> str:
    """Strict-layer full V2-style alert; only a fresh, globally unique plan."""
    alert = payload.get("alert_payload") or {}
    if alert.get("action") != "ALERT" or not alert.get("plans"):
        raise ValueError("没有可发送的 ALERT 计划")
    return _full_strict_message(payload, alert_mode=True)


def load_notification_state(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    target = Path(path)
    if not target.is_file():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save_notification_state(path: str | Path, state: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(target)


def plan_notification(
    payload: dict[str, Any],
    state: dict[str, Any] | None,
    now_ms: int,
    report_minutes: int = 30,
    force: bool = False,
    brief_max_age_ms: int = FRESHNESS_LIMIT_MS,
) -> tuple[str | None, str | None, dict[str, Any]]:
    """Decide deduped Telegram push: alert on new plan, else periodic brief.

    New alerts keep the original 150-second freshness gate.  A periodic
    observation brief may use the latest closed 5M bar up to
    ``brief_max_age_ms`` (always below one 5M bar), so GitHub schedule jitter
    does not silence the status updates.  ``force`` only bypasses the report
    interval, never the freshness guard.

    Returns (kind, message, next_state).  The caller must send the message
    successfully before saving next_state; otherwise retry on the next run.
    """
    old = dict(state or {})
    alert = payload.get("alert_payload") or {}
    plans = alert.get("plans") or []
    kind: str | None = None
    message: str | None = None
    slot = now_ms // (report_minutes * 60_000) if report_minutes > 0 else None
    if alert.get("action") == "ALERT" and plans:
        p = plans[0]
        if old.get("last_alert_plan_id") != p.get("plan_id"):
            kind = "alert"
            message = build_alert_message(payload)
            old["last_alert_plan_id"] = p.get("plan_id")
            old["last_alert_ms"] = int(now_ms)
            old["last_sent_ms"] = int(now_ms)
        if slot is not None:
            old["last_brief_slot"] = slot
    elif report_minutes > 0 and (force or old.get("last_brief_slot") != slot):
        last_sent = _finite(old.get("last_sent_ms"))
        gap_ok = (
            last_sent is None
            or int(now_ms) - int(last_sent) >= report_minutes * 60_000
            or int(now_ms) < int(last_sent)
        )
        fresh_ok = bool((payload.get("freshness") or {}).get("ok"))
        age = _finite((payload.get("freshness") or {}).get("age_ms"))
        brief_limit = min(max(int(brief_max_age_ms), FRESHNESS_LIMIT_MS), M5 - 1)
        valid_results = any(
            isinstance(result, dict) and result.get("valid")
            for result in (payload.get("results") or [])
        )
        # A brief is still the latest closed 5M bar when it is under M5 old.
        # Between 150s and brief_limit it is observation-only; alerts above
        # remain blocked by the unchanged 150s freshness gate.
        latest_bar_brief_ok = (
            age is not None and 0 <= age <= brief_limit and valid_results
        )
        # A stale round must not send a fresh-looking brief. The one allowed
        # exception is an explanatory brief that explicitly says a qualified
        # plan is now expired and was NOT sent.
        may_brief = fresh_ok or latest_bar_brief_ok or bool(alert.get("qualified_plans"))
        if (force or gap_ok) and may_brief:
            kind = "brief"
            message = build_brief_message(payload)
            old["last_brief_slot"] = slot
            old["last_sent_ms"] = int(now_ms)
    old["last_scan_ms"] = int(now_ms)
    old["last_action"] = alert.get("action")
    return kind, message, old


def render_report(payload: dict[str, Any]) -> str:
    alert = payload.get("alert_payload") or {}
    freshness = payload.get("freshness") or {}
    results = payload.get("results") or []
    lines = [
        "# 天赐 V3 · 独立严格复核（只读）",
        "",
        f"**生成时间：** {payload.get('generated_at_cst')}　｜　**行情源：** {payload.get('exchange')}　｜　**只读：是**　｜　**已推送/下单：否**",
        "",
        "> 只有**有效数据、通过全部 V2 硬条件、且仍在 150 秒时效内**的全局唯一 `selected` 才能进入提醒队列；其他候选只作观察层。",
        "",
        "## 1. 时效闸门",
        "",
        f"- 5M 收盘边界：**{freshness.get('cut_cst', '—')}**",
        f"- 实际决策时间：**{freshness.get('decision_cst', '—')}**",
        f"- 年龄：**{('%.1f' % (freshness['age_ms'] / 1000)) if freshness.get('age_ms') is not None else '—'} 秒**；规则上限 {freshness.get('limit_ms', FRESHNESS_LIMIT_MS) / 1000:.0f} 秒。",
        f"- 时效判定：**{'通过' if freshness.get('ok') else '未通过'}** — {freshness.get('reason', '—')}",
        "",
        "## 2. V2 严格层｜全局唯一提醒队列",
        "",
        f"**本轮动作：{alert.get('action', 'WAIT')}。** {alert.get('reason', '')}",
        "",
    ]

    if alert.get("plans"):
        for p in alert["plans"]:
            lines += [
                f"### {p['symbol']} · {p['name']}（{'多' if p['direction'] == 1 else '空'}）",
                "",
                f"- 计划 ID：`{p['plan_id']}`　｜　规则分：**{p['score']}/100**　｜　阶段：**{p.get('stage', '—')}**",
                f"- 单点入场 **{_fmt(p['entry'])}** ｜ 止损 **{_fmt(p['stop'])}** ｜ TP1 **{_fmt(p['tp1'])}** ｜ TP2 **{_fmt(p['tp2'])}**",
                f"- 扫单极值 {_fmt(p.get('sweep_extreme'))} ｜ 有效至 **{p['expires_at_cst']}**",
                "- 这只表示规则复核通过，不是收益保证或下单指令。",
                "",
            ]
    else:
        lines += ["**提醒队列为空。**", ""]
        if alert.get("qualified_plans"):
            lines += [
                "已有通过 V2 硬条件的候选，但时效闸门未通过，所以 **没有发提醒**：",
                "",
            ]
            for p in alert["qualified_plans"]:
                lines.append(
                    f"- {p['symbol']} {p['name']}｜分 {p['score']}｜计划 ID `{p['plan_id']}`｜结论：不补发旧信号"
                )
            lines.append("")

    if alert.get("qualified_plans"):
        lines += [
            "### 通过硬条件的候选（全局排序）",
            "",
            "| 排名 | 标的 | 方案 | 方向 | 分 | 入场 | 止损 | TP1 | TP2 | 距入场(止损倍数) | 计划ID |",
            "|---:|---|---|---|---:|---:|---:|---:|---:|---:|---|",
        ]
        for idx, p in enumerate(alert["qualified_plans"], 1):
            lines.append(
                f"| {idx} | {p['symbol']} | {p['name']} | {'多' if p['direction'] == 1 else '空'} | {p['score']} | {_fmt(p['entry'])} | {_fmt(p['stop'])} | {_fmt(p['tp1'])} | {_fmt(p['tp2'])} | {_fmt(p.get('distance_in_sl'))} | `{p['plan_id']}` |"
            )
        lines += [
            "",
            "全局唯一规则：只保留排序第 1 的一个；其他合格候选也不进入提醒队列。",
            "",
        ]

    lines += ["## 3. 观察层｜四候选（未通过者永不进入提醒队列）", ""]
    for res in results:
        symbol = res.get("symbol", "—")
        lines += [f"### {symbol}", ""]
        if not res.get("valid"):
            lines += ["- 数据无效：" + _cell("；".join(res.get("errors") or ["未知错误"])), ""]
            continue
        best = res.get("best") or {}
        lines += [
            f"- 参考价 {_fmt(res.get('price'))}；最佳原始候选：{best.get('name', '—')}（{best.get('score', '—')} 分，阶段 {best.get('stage', '—')}，{best.get('msg', '—')}）。",
            f"- K线：{json.dumps(res.get('closed_candle_counts') or {}, ensure_ascii=False)}；成交量/资金：{json.dumps(res.get('flow') or {}, ensure_ascii=False)}",
            "",
            "| 候选 | 方向 | 入场 | 止损 | TP1 | TP2 | 分 | 阶段 | 未通过原因 |",
            "|---|---|---:|---:|---:|---:|---:|---:|---|",
        ]
        for row in res.get("rows") or []:
            why = "；".join(row.get("why") or []) or "通过全部硬条件"
            lines.append(
                "| "
                + " | ".join(
                    [
                        _cell(row.get("name", "—")),
                        "多" if row.get("direction") == 1 else "空",
                        _fmt(row.get("entry")),
                        _fmt(row.get("stop")),
                        _fmt(row.get("tp1")),
                        _fmt(row.get("tp2")),
                        str(row.get("score", "—")),
                        str(row.get("stage", "—")),
                        _cell(why),
                    ]
                )
                + " |"
            )
        lines.append("")

    lines += [
        "## 4. 参数与边界",
        "",
        "- V2 严格层只覆盖 BTC/ETH；使用原版固定点差：BTC 止损350 / TP1 600 / TP2 750，ETH 止损12 / TP1 20 / TP2 25。",
        f"- 当前窗口：4H{DEFAULT_LIMITS['4h']} / 1H{DEFAULT_LIMITS['1h']} / 15M{DEFAULT_LIMITS['15m']} / 5M{DEFAULT_LIMITS['5m']} 根已收盘K线；原V2标准窗口120–200根，以上为用户最新适配口径，不宣称原始基准完全复现。",
        "- 本层不混入雷达自定义百分比风控、EasiCoin逐币杠杆、AI观察或ATR/1.5R单目标；那些继续属于观察层。",
        "- 仅使用闭合K线；未计手续费、滑点、资金费、强平模型；规则分是规则匹配度，不是胜率。无账户/下单接口；Telegram仅在显式 --notify telegram 时发送。",
        "- 计划有效期为 5M 收盘边界后 15 分钟；新开单告警硬时效为 150 秒。"
        "观察简报可使用最新已收盘 5M K线（上限低于 300 秒，由 --brief-max-age-seconds 控制）；过期不补发旧信号。",
        "",
        "> 仅研究复核，不构成投资建议。",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="天赐 V3 独立严格复核（只读）")
    sub = parser.add_subparsers(dest="cmd")
    p = sub.add_parser("scan", help="按当前已收盘K线扫描 BTC/ETH")
    p.add_argument("--exchange", choices=["auto", "binance", "okx"], default="auto")
    p.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
    p.add_argument("--output-dir", default=str(HERE / "reports"))
    p.add_argument("--notify", choices=["none", "telegram"], default="none")
    p.add_argument("--state-file", default=".tianci_v3/state.json")
    p.add_argument("--report-minutes", type=int, default=30)
    p.add_argument(
        "--brief-max-age-seconds",
        type=int,
        default=150,
        help="观察简报允许的最新5M收盘数据年龄上限（150–299秒；新开单告警仍固定150秒）",
    )
    p.add_argument(
        "--force-brief",
        action="store_true",
        help="仅手动：跳过简报冷却；超过150秒的数据仍只能作为观察简报，且受 --brief-max-age-seconds 限制",
    )
    sub.add_parser("test-telegram", help="只发送一条Telegram测试，不读取行情")
    args = parser.parse_args(argv)
    if args.cmd == "test-telegram":
        try:
            sent = send_telegram("天赐 V3｜Telegram测试成功。本条不含行情或交易信号。")
        except Exception as exc:  # noqa: BLE001
            print(f"TELEGRAM_ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        if not sent:
            print("TELEGRAM_ERROR: 未配置 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID", file=sys.stderr)
            return 1
        print("telegram_test_sent=true")
        return 0
    if args.cmd != "scan":
        parser.print_help()
        return 0
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    try:
        payload = scan(args.exchange, symbols, Path(args.output_dir))
    except Exception as exc:  # noqa: BLE001
        print(f"SCAN_ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    for result in payload["results"]:
        best = result.get("best") or {}
        print(
            f"{result.get('symbol')}: valid={result.get('valid')} best={best.get('score')} "
            f"{best.get('name')} stage={best.get('stage')} qualified={result.get('qualified')}"
        )
    alert = payload["alert_payload"]
    print(
        f"action={alert.get('action')} reason={alert.get('reason')} "
        f"age_ms={(payload.get('freshness') or {}).get('age_ms')}"
    )
    print("report:", Path(args.output_dir) / "v3_latest.md")
    if args.notify == "telegram":
        if args.report_minutes < 0:
            print("SCAN_ERROR: --report-minutes must be >= 0", file=sys.stderr)
            return 1
        if not FRESHNESS_LIMIT_MS // 1000 <= args.brief_max_age_seconds < M5 // 1000:
            print(
                "SCAN_ERROR: --brief-max-age-seconds must be between 150 and 299",
                file=sys.stderr,
            )
            return 1
        state = load_notification_state(args.state_file)
        kind, message, new_state = plan_notification(
            payload,
            state,
            payload["generated_at_ms"],
            args.report_minutes,
            force=args.force_brief,
            brief_max_age_ms=args.brief_max_age_seconds * 1000,
        )
        if message is not None:
            (Path(args.output_dir) / "v3_latest_telegram.txt").write_text(
                message + "\n", encoding="utf-8"
            )
            try:
                sent = send_telegram(message)
            except Exception as exc:  # noqa: BLE001
                print(f"TELEGRAM_ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
                return 1
            if not sent:
                print("TELEGRAM_ERROR: 未配置 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID", file=sys.stderr)
                return 1
            new_state["last_sent_kind"] = kind
            new_state["last_sent_ms"] = payload["generated_at_ms"]
            save_notification_state(args.state_file, new_state)
            print(f"telegram_sent={kind}")
        else:
            save_notification_state(args.state_file, new_state)
            print("telegram_sent=none (dedupe/slot or stale)")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    raise SystemExit(main())
