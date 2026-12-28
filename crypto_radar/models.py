from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Candle:
    open_time: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_time: int
    quote_volume: float
    trades: int
    taker_buy_base: float
    taker_buy_quote: float


@dataclass
class SwingPoint:
    index: int
    price: float
    time: int
    kind: str  # "high" or "low"


@dataclass
class TimeframeState:
    tf: str
    bars: list[Candle]
    bias: float
    label: str
    ema20: float
    ema50: float
    ema_slope: float
    macd: float
    macd_signal: float
    macd_hist: float
    macd_hist_slope: float
    rsi: float
    atr: float
    close: float
    range_high: float
    range_low: float
    range_pos: float
    volume_ratio: float
    signed_volume: float
    taker_imbalance: float
    cvd_proxy: float
    structure_text: str
    swing_highs: list[SwingPoint] = field(default_factory=list)
    swing_lows: list[SwingPoint] = field(default_factory=list)


@dataclass
class Level:
    price: float
    side: str  # above / below relative to current price at build time
    weight: float
    touches: int
    high_sources: list[str] = field(default_factory=list)
    low_sources: list[str] = field(default_factory=list)

    @property
    def sources(self) -> list[str]:
        return self.high_sources + self.low_sources


@dataclass
class Plan:
    order_no: int
    kind: str
    side: str  # long / short
    entry: float
    stop: float
    tp1: float
    stop_distance: float
    tp1_distance: float
    rr1: float
    return1_pct: float
    trigger: str
    thesis: str
    countertrend: bool
    priority: str
    score: int = 0
    score_parts: dict[str, int] = field(default_factory=dict)
    level: Level | None = None
    checks: list[str] = field(default_factory=list)
    invalidation_price: float = 0.0
    risk_cap_applied: bool = False
    risk_floor_applied: bool = False
    evidence: dict[str, Any] = field(default_factory=dict)
    trend_aligned: bool = True
    gate_passed: bool = True
    gate_reasons: list[str] = field(default_factory=list)
    entry_distance_r: float | None = None
    sequence_stage: int = 0
    sequence_msg: str = ""
    sequence_events: dict[str, Any] = field(default_factory=dict)
    structural_target_ok: bool = True
    blocking_levels: list[dict[str, Any]] = field(default_factory=list)

    @property
    def stop_pct(self) -> float:
        return self.stop_distance / self.entry * 100.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "order_no": self.order_no,
            "kind": self.kind,
            "side": self.side,
            "entry": self.entry,
            "stop": self.stop,
            "tp1": self.tp1,
            "stop_distance": self.stop_distance,
            "tp1_distance": self.tp1_distance,
            "rr1": round(self.rr1, 3),
            "stop_pct": round(self.stop_pct, 4),
            "return1_pct": round(self.return1_pct, 3),
            "trigger": self.trigger,
            "thesis": self.thesis,
            "countertrend": self.countertrend,
            "priority": self.priority,
            "score": self.score,
            "score_parts": self.score_parts,
            "checks": self.checks,
            "invalidation_price": self.invalidation_price,
            "risk_cap_applied": self.risk_cap_applied,
            "risk_floor_applied": self.risk_floor_applied,
            "evidence": self.evidence,
            "trend_aligned": self.trend_aligned,
            "gate_passed": self.gate_passed,
            "gate_reasons": self.gate_reasons,
            "entry_distance_r": None if self.entry_distance_r is None else round(self.entry_distance_r, 4),
            "sequence_stage": self.sequence_stage,
            "sequence_msg": self.sequence_msg,
            "sequence_events": self.sequence_events,
            "structural_target_ok": self.structural_target_ok,
            "blocking_levels": self.blocking_levels,
            "level": (
                {
                    "price": self.level.price,
                    "weight": self.level.weight,
                    "touches": self.level.touches,
                    "sources": self.level.sources,
                }
                if self.level
                else None
            ),
        }


@dataclass
class SymbolAnalysis:
    symbol: str
    base: str
    price: float
    quote_volume: float
    price_change_pct: float
    tick_size: float
    funding_rate: float
    mark_price: float
    timeframes: dict[str, TimeframeState]
    levels_above: list[Level]
    levels_below: list[Level]
    plans: list[Plan]
    primary_direction: str
    operation: str
    watch: Plan | None
    fib: dict[str, Any]
    invalidation_text: str
    narrative: str
    eight_steps: list[tuple[str, str]]
    score_parts: dict[str, int]
    score_total: int
    score_status: str
    role_table: list[tuple[str, str]]
    scenario: str
    eligible: bool = True
    exclusion_reason: str = ""
    invalid_plans: list[str] = field(default_factory=list)
    scanner_note: str = ""
    risk_mode: str = "atr"
    provider: str = "binance"
    leverage: float = 200.0
    leverage_source: str = "manual"
    min_loss_pct: float = 120.0  # percent of margin
    max_loss_pct: float = 200.0  # percent of margin, not percent of price
    account_equity_usdt: float = 10_000.0
    margin_per_trade_usdt: float = 100.0
    open_interest_usd: float | None = None
    open_interest_contracts: float | None = None
    oi_change_pct: float | None = None
    oi_window: str = "12×5m"
    taker_buy_ratio: float | None = None
    cvd_proxy: float | None = None
    derivatives_source: str = ""
    derivatives_note: str = ""
    v2: dict[str, Any] | None = None
    funding_available: bool = True
    aicoin: dict[str, Any] | None = None
    price_action: dict[str, Any] | None = None
    order_step: float = 0.0

    @property
    def max_price_stop_pct(self) -> float:
        """Maximum adverse PRICE move implied by the margin loss limit."""
        return self.max_loss_pct / self.leverage if self.leverage > 0 else 0.0

    @property
    def min_price_stop_pct(self) -> float:
        """Minimum adverse PRICE move implied by the margin loss floor."""
        return self.min_loss_pct / self.leverage if self.leverage > 0 else 0.0

    @property
    def notional_per_trade_usdt(self) -> float:
        return self.margin_per_trade_usdt * self.leverage

    def position_for(self, plan: Plan) -> dict[str, float]:
        """Fixed-margin position sizing and P&L for one conditional plan."""
        margin = self.margin_per_trade_usdt
        notional = self.notional_per_trade_usdt
        loss_usdt = margin * plan.stop_pct * self.leverage / 100.0
        gain_usdt = margin * plan.return1_pct * self.leverage / 100.0
        return {
            "account_equity_usdt": self.account_equity_usdt,
            "margin_per_trade_usdt": margin,
            "margin_pct_of_equity": round(margin / self.account_equity_usdt * 100.0, 4) if self.account_equity_usdt > 0 else 0.0,
            "leverage": self.leverage,
            "notional_usdt": round(notional, 2),
            "quantity": round(notional / plan.entry, 8) if plan.entry > 0 else 0.0,
            "stop_loss_usdt": round(loss_usdt, 2),
            "take_profit_usdt": round(gain_usdt, 2),
            "account_loss_pct": round(loss_usdt / self.account_equity_usdt * 100.0, 4) if self.account_equity_usdt > 0 else 0.0,
            "account_gain_pct": round(gain_usdt / self.account_equity_usdt * 100.0, 4) if self.account_equity_usdt > 0 else 0.0,
        }

    def compact_dict(self) -> dict[str, Any]:
        best = self.watch or (self.plans[0] if self.plans else None)
        return {
            "symbol": self.symbol,
            "price": self.price,
            "quote_volume_24h": round(self.quote_volume, 2),
            "price_change_pct": round(self.price_change_pct, 2),
            "funding_rate": self.funding_rate,
            "score": self.score_total,
            "status": self.score_status,
            "score_parts": self.score_parts,
            "primary_direction": self.primary_direction,
                "operation": self.operation,
            "best_order": best.as_dict() if best else None,
            "order_step": self.order_step or self.tick_size,
            "leverage": self.leverage,
            "leverage_source": self.leverage_source,
            "min_loss_pct": self.min_loss_pct,
            "max_loss_pct": self.max_loss_pct,
            "min_price_stop_pct": self.min_price_stop_pct,
            "max_price_stop_pct": self.max_price_stop_pct,
            "account_equity_usdt": self.account_equity_usdt,
            "margin_per_trade_usdt": self.margin_per_trade_usdt,
            "position_management": self.position_for(best) if best else None,
            "open_interest_usd": self.open_interest_usd,
            "oi_change_pct": self.oi_change_pct,
            "oi_window": self.oi_window,
            "taker_buy_ratio": self.taker_buy_ratio,
            "cvd_proxy": self.cvd_proxy,
            "derivatives_source": self.derivatives_source,
            "derivatives_note": self.derivatives_note,
            "tianci_v2_status": (
                {
                    "valid": self.v2.get("valid"), "qualified": self.v2.get("qualified"),
                    "score": self.v2.get("score"), "conclusion": self.v2.get("conclusion"),
                } if self.v2 else None
            ),
        }

    def full_dict(self) -> dict[str, Any]:
        out = self.compact_dict()
        best = self.watch or (self.plans[0] if self.plans else None)
        plan_dicts: list[dict[str, Any]] = []
        for plan in self.plans:
            item = plan.as_dict()
            item.update(self.position_for(plan))
            plan_dicts.append(item)
        out.update(
            {
                "mark_price": self.mark_price,
                "levels_above": [
                    {
                        "price": x.price,
                        "weight": x.weight,
                        "touches": x.touches,
                        "sources": x.sources,
                    }
                    for x in self.levels_above
                ],
                "levels_below": [
                    {
                        "price": x.price,
                        "weight": x.weight,
                        "touches": x.touches,
                        "sources": x.sources,
                    }
                    for x in self.levels_below
                ],
                "plans": plan_dicts,
                "timeframes": {
                    tf: {
                        "label": s.label,
                        "bias": round(s.bias, 4),
                        "close": s.close,
                        "ema20": s.ema20,
                        "ema50": s.ema50,
                        "rsi": round(s.rsi, 2),
                        "macd": s.macd,
                        "macd_signal": s.macd_signal,
                        "macd_hist": s.macd_hist,
                        "atr": s.atr,
                        "range_high": s.range_high,
                        "range_low": s.range_low,
                        "volume_ratio": round(s.volume_ratio, 3),
                        "structure": s.structure_text,
                    }
                    for tf, s in self.timeframes.items()
                },
                "fib": self.fib,
                "eight_steps": self.eight_steps,
                "role_table": self.role_table,
                "narrative": self.narrative,
                "invalidation_text": self.invalidation_text,
                "invalidation_price": best.invalidation_price if best else None,
                "scenario": self.scenario,
                "eligible": self.eligible,
                "leverage": self.leverage,
                "leverage_source": self.leverage_source,
                "min_loss_pct": self.min_loss_pct,
                "max_loss_pct": self.max_loss_pct,
                "min_price_stop_pct": self.min_price_stop_pct,
                "max_price_stop_pct": self.max_price_stop_pct,
                "exclusion_reason": self.exclusion_reason,
                "invalid_plans": self.invalid_plans,
                "scanner_note": self.scanner_note,
                "tianci_v2": self.v2,
                "aicoin_liquidation": self.aicoin,
                "price_action": self.price_action,
            }
        )
        return out
