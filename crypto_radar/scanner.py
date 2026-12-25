from __future__ import annotations

import csv
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .analysis import analyze_symbol
from .exchange import BinanceFutures, OKXFutures, ExchangeError, TIMEFRAMES, fetch_all_frames, get_perpetual_universe
from .models import SymbolAnalysis
from .report import best_order_message, render_markdown


Progress = Callable[[int, int, str], None]


@dataclass
class ScanResult:
    meta: dict[str, Any]
    results: list[SymbolAnalysis]
    ranked: list[SymbolAnalysis]
    errors: dict[str, str]

    @property
    def best(self) -> SymbolAnalysis | None:
        return self.ranked[0] if self.ranked else None


def _default_progress(done: int, total: int, symbol: str) -> None:
    if done == total or done == 1 or done % 25 == 0:
        print(f"[fetch] {done}/{total}  {symbol}", file=sys.stderr, flush=True)


def _run_scan_client(
    client: Any,
    *,
    symbols: list[str] | None = None,
    min_volume: float = 5_000_000.0,
    limit: int = 100,
    workers: int = 6,
    max_symbols: int | None = None,
    risk_mode: str = "atr",
    leverage: float = 200.0,
    max_loss_pct: float = 200.0,
    progress: Progress | None = None,
) -> ScanResult:
    progress = progress or _default_progress
    now_ms = client.server_time()
    info = client.exchange_info()
    universe, ticks = get_perpetual_universe(info)
    if symbols:
        requested = [s.strip().upper() for s in symbols if s.strip()]
        unknown = [s for s in requested if s not in universe]
        if unknown:
            raise ValueError("Unknown/inactive USDT perpetual symbol(s): " + ", ".join(unknown))
        selected = requested
    else:
        selected = list(universe)
    tickers = client.ticker_24h()
    premiums = client.premium_index()

    def qvol(sym: str) -> float:
        try:
            return float(tickers.get(sym, {}).get("quoteVolume") or 0.0)
        except Exception:
            return 0.0

    selected = sorted(selected, key=qvol, reverse=True)
    if max_symbols:
        selected = selected[: max(1, max_symbols)]

    frames, errors = fetch_all_frames(client, selected, now_ms, limit=limit, workers=workers, progress=progress)
    results: list[SymbolAnalysis] = []
    for sym in selected:
        if sym not in frames:
            continue
        ticker = tickers.get(sym)
        if not ticker:
            errors[sym] = "missing 24h ticker"
            continue
        try:
            price = float(ticker.get("lastPrice") or 0)
            if price <= 0 or any(len(frames[sym].get(tf, [])) < 55 for tf in TIMEFRAMES):
                errors[sym] = "insufficient closed candles"
                continue
            prem = premiums.get(sym, {})
            a = analyze_symbol(
                symbol=sym,
                base=universe[sym].get("baseAsset", sym),
                frames={tf: frames[sym][tf] for tf in TIMEFRAMES},
                price=price,
                tick=ticks.get(sym, 0.0),
                quote_volume=qvol(sym),
                price_change_pct=float(ticker.get("priceChangePercent") or 0.0),
                funding_rate=float(prem.get("lastFundingRate") or 0.0),
                mark_price=float(prem.get("markPrice") or price),
                min_volume=min_volume,
                risk_mode=risk_mode,
                provider=getattr(client, "provider", "binance"),
                leverage=leverage,
                max_loss_pct=max_loss_pct,
            )
            results.append(a)
        except Exception as exc:
            errors[sym] = f"{type(exc).__name__}: {exc}"

    eligible = [x for x in results if x.eligible]
    rank_pool = eligible if eligible else results
    ranked = sorted(rank_pool, key=lambda x: (x.score_total, x.score_parts.get("大周期趋势", 0), x.quote_volume), reverse=True)
    # If explicit symbols were supplied, put a valid plan first even when the
    # liquidity filter would normally exclude it from the global ranking.
    if symbols and results:
        explicit = sorted(results, key=lambda x: (x.score_total, x.quote_volume), reverse=True)
        ranked = explicit

    cst = timezone(timedelta(hours=8))
    now_dt = datetime.fromtimestamp(now_ms / 1000.0, timezone.utc)
    meta = {
        "generated_at_utc": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "now_utc": now_dt.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "now_cst": now_dt.astimezone(cst).strftime("%Y-%m-%d %H:%M:%S UTC+8"),
        "exchange": getattr(client, "display_name", type(client).__name__),
        "provider": getattr(client, "provider", "binance"),
        "endpoint": client.base_url,
        "universe_total": len(universe),
        "selected": len(selected),
        "analyzed": len(results),
        "eligible": len(eligible),
        "min_volume": min_volume,
        "limit": limit,
        "timeframes": TIMEFRAMES,
        "score_weights": {
            "大周期趋势": 25,
            "多周期共振": 20,
            "裸K结构": 15,
            "量价资金面": 15,
            "动能判断": 10,
            "斐波那契": 10,
            "流动性位置": 5,
        },
        "risk_policy": {
            "leverage": leverage,
            "max_loss_pct": max_loss_pct,
            "max_loss_pct_basis": "margin",
            "max_price_stop_pct": max_loss_pct / leverage,
            "take_profit_rr": 1.2,
        },
        "point_mode": {
            "atr": "Stop baseline = ATR14(5m); price stop capped at max loss % / leverage; take profit = 1.2 * actual stop distance",
            "percent": "Stop baseline = entry price * 0.53%; price stop capped at max loss % / leverage; take profit = 1.2 * actual stop distance",
            "absolute": "Stop baseline = 12 price units; price stop capped at max loss % / leverage; take profit = 1.2 * actual stop distance",
        }.get(risk_mode, risk_mode),
        "risk_mode": risk_mode,
        "errors": errors,
        "note": "Research-only rule-based technical scan. No order execution. Not a win-rate model.",
    }
    return ScanResult(meta=meta, results=results, ranked=ranked, errors=errors)


def run_scan(
    client: Any | None = None,
    *,
    exchange: str = "auto",
    symbols: list[str] | None = None,
    min_volume: float = 5_000_000.0,
    limit: int = 100,
    workers: int = 6,
    max_symbols: int | None = None,
    risk_mode: str = "atr",
    leverage: float = 200.0,
    max_loss_pct: float = 200.0,
    progress: Progress | None = None,
) -> ScanResult:
    """Scan using Binance, OKX, or automatic Binance→OKX fallback.

    GitHub-hosted runners are commonly in a region where Binance Futures
    returns HTTP 451; the same scan is transparently run on OKX's USDT linear
    perpetual market when `exchange="auto"`.
    """
    exchange = (exchange or "auto").lower()
    if client is not None:
        candidates: list[Any] = [client]
    elif exchange == "binance":
        candidates = [BinanceFutures()]
    elif exchange == "okx":
        candidates = [OKXFutures()]
    elif exchange == "auto":
        candidates = [BinanceFutures(), OKXFutures()]
    else:
        raise ValueError("exchange must be auto, binance or okx")
    reasons: list[str] = []
    for c in candidates:
        provider = getattr(c, "provider", type(c).__name__)
        try:
            result = _run_scan_client(
                c,
                symbols=symbols,
                min_volume=min_volume,
                limit=limit,
                workers=workers,
                max_symbols=max_symbols,
                risk_mode=risk_mode,
                leverage=leverage,
                max_loss_pct=max_loss_pct,
                progress=progress,
            )
            if reasons:
                result.meta["fallback_notes"] = reasons
            return result
        except ExchangeError as exc:
            reasons.append(f"{provider}: {exc}")
            print(f"[provider] {provider} 不可用：{exc}；尝试下一个行情源。", file=sys.stderr, flush=True)
            continue
    raise ExchangeError("所有行情源均不可用；" + " | ".join(reasons))


def save_result(result: ScanResult, out_dir: str | Path) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    best = result.best
    if best is None:
        raise ValueError("No analyzed symbols; nothing to save.")
    md = render_markdown(best, result.meta, result.ranked)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    latest_md = out / "latest.md"
    latest_json = out / "latest.json"
    best_json = out / "best_order.json"
    best_txt = out / "best_order.txt"
    all_plans_csv = out / "all_plans.csv"
    stamp_md = out / f"scan_{stamp}.md"
    stamp_json = out / f"scan_{stamp}.json"

    payload = {
        "schema_version": "1.0",
        "meta": result.meta,
        "best_order": best.full_dict(),
        "leaderboard_top50": [x.compact_dict() for x in result.ranked[:50]],
        "top_details": [x.full_dict() for x in result.ranked[:10]],
    }
    best_payload = {
        "schema_version": "1.0",
        "meta": result.meta,
        "best_order": best.full_dict(),
    }
    for path, text in (
        (latest_md, md),
        (latest_json, json.dumps(payload, ensure_ascii=False, indent=2)),
        (best_json, json.dumps(best_payload, ensure_ascii=False, indent=2)),
        (best_txt, best_order_message(best, result.meta)),
        (stamp_md, md),
        (stamp_json, json.dumps(payload, ensure_ascii=False, indent=2)),
    ):
        path.write_text(text, encoding="utf-8")
    # Every analyzed coin gets all four conditional long/short plans with its
    # OWN entry, stop, take profit, stop %, RR and risk-cap flag in this table.
    with all_plans_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "symbol", "price", "score", "status", "plan_no", "kind", "side",
            "entry", "stop", "take_profit", "stop_pct", "risk_reward",
            "reward_pct", "leverage", "margin_loss_pct", "margin_gain_pct",
            "max_loss_pct_margin", "max_price_stop_pct", "risk_cap_applied",
        ])
        for analysis in result.results:
            for plan in analysis.plans:
                writer.writerow([
                    analysis.symbol, analysis.price, analysis.score_total, analysis.score_status,
                    plan.order_no, plan.kind, plan.side, plan.entry, plan.stop, plan.tp1,
                    f"{plan.stop_pct:.4f}", f"{plan.rr1:.4f}", f"{plan.return1_pct:.4f}",
                    analysis.leverage, f"{plan.stop_pct * analysis.leverage:.4f}",
                    f"{plan.return1_pct * analysis.leverage:.4f}",
                    analysis.max_loss_pct, analysis.max_price_stop_pct,
                    str(plan.risk_cap_applied).lower(),
                ])
    return {
        "markdown": latest_md,
        "json": latest_json,
        "best_order": best_json,
        "best_order_text": best_txt,
        "all_plans": all_plans_csv,
        "timestamped_markdown": stamp_md,
        "timestamped_json": stamp_json,
    }


def print_summary(result: ScanResult, outputs: dict[str, Path] | None = None) -> None:
    from .report import render_console_leaderboard

    print("")
    print(render_console_leaderboard(result.ranked, 10))
    best = result.best
    if best:
        print("")
        print(best_order_message(best, result.meta))
    print("")
    print(
        f"扫描 {result.meta['analyzed']} 个永续合约，评优池 {result.meta['eligible']} 个；"
        f"错误 {len(result.errors)} 个。"
    )
    if outputs:
        print("报告：" + str(outputs["markdown"]))
        print("最优单 JSON：" + str(outputs["best_order"]))
