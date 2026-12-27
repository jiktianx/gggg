from __future__ import annotations

import csv
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .analysis import analyze_symbol
from .aicoin import fetch_liquidation_rail
from .exchange import (
    BinanceFutures, OKXFutures, ExchangeError, TIMEFRAMES,
    fetch_all_frames, get_perpetual_universe, normalize_timeframe_limits,
)
from .leverage import LeverageBook, load_easicoin_leverage
from .models import SymbolAnalysis
from .report import best_order_message, render_markdown
from .v2 import (
    V2_RULES, V2_THRESHOLD, V2_WEIGHTS, evaluate_tianci_v2, render_v2_report,
)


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
    limit: int | dict[str, int] | None = None,
    workers: int = 6,
    max_symbols: int | None = None,
    risk_mode: str = "atr",
    leverage_override: float | None = None,
    leverage_map: dict[str, float] | None = None,
    leverage_source: str = "EasiCoin",
    min_loss_pct: float = 120.0,
    max_loss_pct: float = 200.0,
    account_equity_usdt: float = 10_000.0,
    margin_per_trade_usdt: float = 100.0,
    progress: Progress | None = None,
) -> ScanResult:
    progress = progress or _default_progress
    now_ms = client.server_time()
    info = client.exchange_info()
    universe, ticks = get_perpetual_universe(info)
    if leverage_override is not None:
        leverage_by_symbol = {sym: float(leverage_override) for sym in universe}
        missing_leverage: list[str] = []
    elif leverage_map:
        leverage_by_symbol = {sym: float(leverage_map[sym]) for sym in universe if sym in leverage_map}
        missing_leverage = sorted(sym for sym in universe if sym not in leverage_by_symbol)
    else:
        raise ValueError("No leverage mapping available")
    if symbols:
        requested = [s.strip().upper() for s in symbols if s.strip()]
        unknown = [s for s in requested if s not in universe]
        if unknown:
            raise ValueError("Unknown/inactive USDT perpetual symbol(s): " + ", ".join(unknown))
        no_leverage = [s for s in requested if s not in leverage_by_symbol]
        if no_leverage:
            raise ValueError("No EasiCoin leverage parameter for: " + ", ".join(no_leverage))
        selected = requested
    else:
        selected = list(leverage_by_symbol)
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

    frame_limits = normalize_timeframe_limits(limit)
    frames, errors = fetch_all_frames(client, selected, now_ms, limit=frame_limits, workers=workers, progress=progress)
    derivatives: dict[str, dict[str, Any]] = {}
    if hasattr(client, "derivatives_snapshot"):
        def fetch_derivatives(sym: str) -> tuple[str, dict[str, Any]]:
            return sym, client.derivatives_snapshot(sym)
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = {pool.submit(fetch_derivatives, s): s for s in selected if s in frames}
            for future in as_completed(futures):
                sym = futures[future]
                try:
                    _, metrics = future.result()
                    derivatives[sym] = metrics
                except Exception as exc:
                    errors[sym] = f"derivatives enrichment: {type(exc).__name__}: {exc}"
        print(f"[derivatives] enriched {len(derivatives)}/{len(frames)} symbols", file=sys.stderr, flush=True)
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
            dm = derivatives.get(sym, {})
            funding_optional = dm.get("funding_rate")
            if funding_optional is None:
                funding_optional = prem.get("lastFundingRate")
            try:
                funding_optional = float(funding_optional) if funding_optional is not None else None
                if funding_optional is not None and not math.isfinite(funding_optional):
                    funding_optional = None
            except (TypeError, ValueError):
                funding_optional = None
            funding = float(funding_optional or 0.0)
            # For venues with real taker-buy columns we can derive aggregate
            # taker buy ratio and CVD from the last 12 closed 5m candles.
            taker_ratio = dm.get("taker_buy_ratio")
            cvd = dm.get("cvd_proxy")
            # OKX candles deliberately carry no real taker-buy column. Never
            # turn the placeholder half-volume into a synthetic flow score.
            if taker_ratio is None and getattr(client, "provider", "") != "okx":
                recent = frames[sym].get("5m", [])[-12:]
                total = sum(b.quote_volume for b in recent)
                if total > 0 and any(b.taker_buy_quote > 0 for b in recent):
                    buy = sum(b.taker_buy_quote for b in recent)
                    taker_ratio = buy / total
                    cvd = (2.0 * buy - total) / total
            a = analyze_symbol(
                symbol=sym,
                base=universe[sym].get("baseAsset", sym),
                frames={tf: frames[sym][tf] for tf in TIMEFRAMES},
                price=price,
                tick=ticks.get(sym, 0.0),
                quote_volume=qvol(sym),
                price_change_pct=float(ticker.get("priceChangePercent") or 0.0),
                funding_rate=float(funding or 0.0),
                mark_price=float(prem.get("markPrice") or price),
                min_volume=min_volume,
                risk_mode=risk_mode,
                provider=getattr(client, "provider", "binance"),
                leverage=leverage_by_symbol[sym],
                leverage_source=leverage_source,
                min_loss_pct=min_loss_pct,
                max_loss_pct=max_loss_pct,
                account_equity_usdt=account_equity_usdt,
                margin_per_trade_usdt=margin_per_trade_usdt,
                open_interest_usd=dm.get("open_interest_usd"),
                open_interest_contracts=dm.get("open_interest_contracts"),
                oi_change_pct=dm.get("oi_change_pct"),
                oi_window=str(dm.get("oi_window") or "12×5m"),
                taker_buy_ratio=taker_ratio,
                cvd_proxy=cvd,
                derivatives_source=str(dm.get("source") or ""),
                derivatives_note="OKX主动买卖量按币种全合约聚合，不是单一instId逐笔；无公开清算热力图" if getattr(client, "provider", "") == "okx" else "CVD由K线takerBuyQuote计算；OI为该合约官方历史",
                funding_available=funding_optional is not None,
            )
            if sym in {"BTCUSDT", "ETHUSDT"}:
                try:
                    a.v2 = evaluate_tianci_v2(
                        symbol=sym, base=sym.removesuffix("USDT"),
                        frames={tf: frames[sym][tf] for tf in TIMEFRAMES},
                        funding_rate=funding_optional, as_of_ms=now_ms,
                        provider=getattr(client, "provider", ""),
                    )
                except Exception as exc:
                    a.v2 = {
                        "engine": "天赐交易体系·完整版1模式 V2规则复核", "symbol": sym,
                        "valid": False, "qualified": False, "errors": [f"{type(exc).__name__}: {exc}"],
                        "conclusion": "复核层异常，观望；不能将雷达分代替V2分。",
                    }
            results.append(a)
        except Exception as exc:
            errors[sym] = f"{type(exc).__name__}: {exc}"

    # V2 works as an independent sidecar. It never reuses radar's custom
    # scores or ATR stop band, and only a valid closed-bar qualified row can
    # enter the BTC+ETH V2 global selection.
    v2_analyses = [a for a in results if a.v2 and a.v2.get("valid")]
    v2_qualified = [a for a in v2_analyses if a.v2.get("qualified") and a.v2.get("selected")]
    v2_winner: SymbolAnalysis | None = None
    if v2_qualified:
        v2_winner = max(v2_qualified, key=lambda a: (
            a.v2["selected"]["score"], -a.v2["selected"].get("distance_in_sl", float("inf")),
        ))
    if v2_winner:
        wr = v2_winner.v2["selected"]
        v2_global = (
            f"闭合K线通过：{v2_winner.symbol} {wr['name']} {wr['entry']}；"
            "仍须实时守卫、费用与强平核验，不是已触发实盘指令。"
        )
    else:
        v2_global = "观望｜参与复核的BTC/ETH均未通过全部V2硬条件。"
    for a in results:
        if a.v2:
            a.v2["global"] = {
                "selected_symbol": v2_winner.symbol if v2_winner else None,
                "qualified_symbols": [x.symbol for x in v2_qualified],
                "conclusion": v2_global,
                "max_one_plan": True,
            }
    tianci_meta = {
        "engine": "天赐交易体系·完整版1模式 V2规则复核（用户K线定制适配版）",
        "independent_from_radar_score": True, "threshold": V2_THRESHOLD,
        "weights": V2_WEIGHTS, "rules": V2_RULES,
        "data_policy": (
            f"用户最新定制4H{frame_limits['4h']}/1H{frame_limits['1h']}/15M{frame_limits['15m']}/5M{frame_limits['5m']}根已收盘K线；"
            "原始V2窗口为每周期120–200根，超出上限的周期按用户明确指定保留，故称适配版。"
        ),
        "original_v2_min_bars": {"4h": 120, "1h": 120, "15m": 120, "5m": 120},
        "reviewed_symbols": [a.symbol for a in results if a.v2],
        "global": {
            "selected_symbol": v2_winner.symbol if v2_winner else None,
            "qualified_symbols": [x.symbol for x in v2_qualified],
            "conclusion": v2_global, "max_one_plan": True,
        },
    }

    eligible = [x for x in results if x.eligible]
    rank_pool = eligible if eligible else results
    gate_rank = lambda x: bool(x.watch and x.watch.gate_passed)
    ranked = sorted(rank_pool, key=lambda x: (gate_rank(x), x.score_total, x.score_parts.get("4小时及1小时趋势结构", 0), x.quote_volume), reverse=True)
    # If explicit symbols were supplied, put a valid plan first even when the
    # liquidity filter would normally exclude it from the global ranking.
    if symbols and results:
        explicit = sorted(results, key=lambda x: (gate_rank(x), x.score_total, x.quote_volume), reverse=True)
        ranked = explicit

    # AiCoin public heatmap pages expose key liquidation rails. Enrich the
    # current research candidates plus BTC/ETH; never let missing values block
    # the scan and never mix one venue's liquidation amounts with another.
    aicoin_targets: list[SymbolAnalysis] = []
    seen_targets: set[str] = set()
    for a in list(ranked[:10]) + [x for x in results if x.symbol in {"BTCUSDT", "ETHUSDT"}]:
        if a.symbol not in seen_targets:
            seen_targets.add(a.symbol); aicoin_targets.append(a)
    if aicoin_targets and not getattr(client, "disable_external_enrichment", False):
        def fetch_aicoin(a: SymbolAnalysis) -> tuple[SymbolAnalysis, dict[str, Any]]:
            return a, fetch_liquidation_rail(a.symbol, preferred_venue="okx" if getattr(client, "provider", "") == "okx" else "binance")
        with ThreadPoolExecutor(max_workers=3) as pool:
            for future in as_completed([pool.submit(fetch_aicoin, a) for a in aicoin_targets]):
                try:
                    a, data = future.result()
                    a.aicoin = data
                except Exception as exc:
                    print(f"[aicoin] enrichment error: {type(exc).__name__}: {exc}", file=sys.stderr)
    aicoin_coverage = {
        "source": "AiCoin public liquidation-heatmap pages (server-rendered key liquidation rails; no API credential used)",
        "requested": [a.symbol for a in aicoin_targets],
        "available": [a.symbol for a in aicoin_targets if a.aicoin and a.aicoin.get("available")],
        "missing": [a.symbol for a in aicoin_targets if not a.aicoin or not a.aicoin.get("available")],
        "coverage_note": "仅抽取AiCoin页面公开的关键清算档（现价上下8%内各8档）；不是完整时间×价格矩阵。部分小币页面只有Hyperliquid链上数据。",
    }

    cst = timezone(timedelta(hours=8))
    now_dt = datetime.fromtimestamp(now_ms / 1000.0, timezone.utc)
    candle_counts: dict[str, dict[str, float | int]] = {}
    for tf in TIMEFRAMES:
        counts = [len(frames[s].get(tf, [])) for s in frames]
        if counts:
            candle_counts[tf] = {
                "requested": frame_limits[tf],
                "min": min(counts), "max": max(counts),
                "avg": round(sum(counts) / len(counts), 2),
            }
    meta = {
        "generated_at_utc": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "now_utc": now_dt.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "now_cst": now_dt.astimezone(cst).strftime("%Y-%m-%d %H:%M:%S UTC+8"),
        "exchange": getattr(client, "display_name", type(client).__name__),
        "provider": getattr(client, "provider", "binance"),
        "endpoint": client.base_url,
        "universe_total": len(universe),
        "easycoin_covered": len(leverage_by_symbol),
        "easycoin_missing": len(missing_leverage),
        "easycoin_missing_examples": missing_leverage[:20],
        "selected": len(selected),
        "analyzed": len(results),
        "eligible": len(eligible),
        "min_volume": min_volume,
        "limit": frame_limits,
        "kline_limits": frame_limits,
        "closed_candle_counts": candle_counts,
        "timeframes": TIMEFRAMES,
        "score_weights": {
            "历史转折点与针头位置": 25,
            "流动性清扫与诱多诱空": 20,
            "4小时及1小时趋势结构": 15,
            "ICT订单块与FVG缺口": 15,
            "成交量与MACD动能": 10,
            "道氏理论及K线形态": 10,
            "斐波那契辅助验证": 5,
        },
        "radar_direction_gate": {
            "rule": "Only plans aligned with the 4H bias (sign-adjusted |bias| >= 0.15) may be the radar's main observation or enter push ranking.",
            "countertrend": "硬否决，高分也不能当选；仍保留在四候选中仅作复盘，不推送入场计划。",
            "neutral": "4H方向不明确时硬否决方向单，状态为观望·无顺势有效候选。",
        },
        "tianci_v2": tianci_meta,
        "aicoin_liquidation": aicoin_coverage,
        "risk_policy": {
            "leverage_source": leverage_source,
            "leverage_basis": "EasiCoin single-position maximum leverage (spPosMaxLeverageE2 / 100)",
            "leverage_by_symbol": "see all_plans.csv",
            "min_loss_pct": min_loss_pct,
            "max_loss_pct": max_loss_pct,
            "max_loss_pct_basis": "margin",
            "min_price_stop_pct": "min_loss_pct / symbol leverage",
            "max_price_stop_pct": "max_loss_pct / symbol leverage",
            "take_profit_rr_min": 1.5,
        },
        "position_policy": {
            "account_equity_usdt": account_equity_usdt,
            "margin_per_trade_usdt": margin_per_trade_usdt,
            "margin_pct_of_equity": margin_per_trade_usdt / account_equity_usdt * 100.0,
            "notional_formula": "margin_per_trade_usdt * symbol leverage",
            "loss_formula": "margin_per_trade_usdt * margin_loss_pct / 100",
            "note": "100 USDT is margin, not notional. Each order's own leverage comes from EasiCoin; four plans are alternatives, not simultaneous orders.",
        },
        "point_mode": {
            "atr": "Stop baseline = ATR14(5m); price stop is clamped so margin loss is in the symbol's band; reward = at least 1.5 * actual stop distance",
            "percent": "Stop baseline = entry price * 0.53%; clamped into the symbol's margin band; reward >= 1.5 * actual stop distance",
            "absolute": "Stop baseline = 12 price units; clamped into the symbol's margin band; reward >= 1.5 * actual stop distance",
        }.get(risk_mode, risk_mode),
        "risk_mode": risk_mode,
        "derivatives_coverage": {
            "open_interest_symbols": sum(1 for a in results if a.open_interest_usd is not None),
            "funding_nonzero_or_explicit": sum(1 for a in results if a.derivatives_source),
            "cvd_proxy_symbols": sum(1 for a in results if a.cvd_proxy is not None),
            "liquidation_heatmap": "unavailable from public exchange REST; no fabricated values",
        },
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
    limit: int | dict[str, int] | None = None,
    workers: int = 6,
    max_symbols: int | None = None,
    risk_mode: str = "atr",
    leverage: float | None = None,
    min_loss_pct: float = 120.0,
    max_loss_pct: float = 200.0,
    account_equity_usdt: float = 10_000.0,
    margin_per_trade_usdt: float = 100.0,
    progress: Progress | None = None,
) -> ScanResult:
    """Scan using Binance, OKX, or automatic Binance→OKX fallback.

    GitHub-hosted runners are commonly in a region where Binance Futures
    returns HTTP 451; the same scan is transparently run on OKX's USDT linear
    perpetual market when `exchange="auto"`.
    """
    exchange = (exchange or "auto").lower()
    leverage_book: LeverageBook | None = None
    leverage_map: dict[str, float] | None = None
    if leverage is None:
        leverage_book = load_easicoin_leverage()
        leverage_map = leverage_book.symbols
        leverage_source = leverage_book.source
    else:
        leverage_source = f"manual override {leverage:g}x"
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
                leverage_override=leverage,
                leverage_map=leverage_map,
                leverage_source=leverage_source,
                min_loss_pct=min_loss_pct,
                max_loss_pct=max_loss_pct,
                account_equity_usdt=account_equity_usdt,
                margin_per_trade_usdt=margin_per_trade_usdt,
                progress=progress,
            )
            if reasons:
                result.meta["fallback_notes"] = reasons
            if leverage_book is not None:
                result.meta["leverage_data"] = {
                    "source": leverage_book.source,
                    "source_url": leverage_book.source_url,
                    "api_url": leverage_book.api_url,
                    "field": leverage_book.field,
                    "as_of_utc": leverage_book.as_of,
                    "live": leverage_book.live,
                    "catalog_symbols": len(leverage_book.symbols),
                }
            else:
                result.meta["leverage_data"] = {"source": leverage_source, "override": leverage}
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
    v2_md = out / "tianci_v2.md"
    v2_json = out / "tianci_v2.json"
    v2_items = [a for a in result.results if a.v2]
    v2_payload = {
        "schema_version": "1.0", "meta": result.meta,
        "tianci_v2": [a.v2 for a in v2_items],
        "aicoin_liquidation": [a.aicoin for a in result.results if a.aicoin],
    }
    v2_markdown = render_v2_report(result.results, result.meta) if v2_items else "# 本轮未分析BTC/ETH，无V2复核\n"

    payload = {
        "schema_version": "1.0",
        "meta": result.meta,
        "best_order": best.full_dict(),
        "leaderboard_top50": [x.compact_dict() for x in result.ranked[:50]],
        "top_details": [x.full_dict() for x in result.ranked[:10]],
        # V3's full-market card must start with a candidate aligned to 4H.
        # Keep details for those candidates even if another countertrend coin
        # has a higher raw score and therefore leads the overall leaderboard.
        "direction_aligned_top_details": [
            x.full_dict()
            for x in sorted(
                [x for x in result.ranked if x.watch and x.watch.trend_aligned],
                key=lambda x: (bool(x.watch.gate_passed), x.score_total, x.quote_volume),
                reverse=True,
            )[:10]
        ],
        # V3 always pushes ETH and BTC plus one high-score supplement.  Their
        # full details must be present even when they fall outside the raw
        # top-10 leaderboard.
        "required_symbol_details": [
            x.full_dict() for x in result.results if x.symbol in {"BTCUSDT", "ETHUSDT"}
        ],
        "tianci_v2": [a.v2 for a in v2_items],
        "aicoin_liquidation": [a.aicoin for a in result.results if a.aicoin],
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
        (v2_md, v2_markdown),
        (v2_json, json.dumps(v2_payload, ensure_ascii=False, indent=2)),
    ):
        path.write_text(text, encoding="utf-8")
    # Every analyzed coin gets all four conditional long/short plans with its
    # OWN entry, stop, take profit, stop %, RR and risk-cap flag in this table.
    with all_plans_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "symbol", "price", "score", "status", "funding_rate", "open_interest_usd",
            "oi_change_pct", "taker_buy_ratio", "cvd_proxy", "plan_no", "kind", "side",
            "entry", "stop", "take_profit", "stop_pct", "risk_reward",
            "reward_pct", "leverage", "leverage_source", "margin_loss_pct", "margin_gain_pct",
            "min_loss_pct_margin", "max_loss_pct_margin", "min_price_stop_pct",
            "max_price_stop_pct", "risk_floor_applied", "risk_cap_applied",
            "account_equity_usdt", "margin_per_trade_usdt", "notional_usdt", "quantity",
            "stop_loss_usdt", "take_profit_usdt", "account_loss_pct", "account_gain_pct",
            "score_parts_json", "patterns_123",
        ])
        for analysis in result.results:
            for plan in analysis.plans:
                position = analysis.position_for(plan)
                writer.writerow([
                    analysis.symbol, analysis.price, analysis.score_total, analysis.score_status,
                    analysis.funding_rate, analysis.open_interest_usd, analysis.oi_change_pct,
                    analysis.taker_buy_ratio, analysis.cvd_proxy,
                    plan.order_no, plan.kind, plan.side, plan.entry, plan.stop, plan.tp1,
                    f"{plan.stop_pct:.4f}", f"{plan.rr1:.4f}", f"{plan.return1_pct:.4f}",
                    analysis.leverage, analysis.leverage_source,
                    f"{plan.stop_pct * analysis.leverage:.4f}",
                    f"{plan.return1_pct * analysis.leverage:.4f}",
                    analysis.min_loss_pct, analysis.max_loss_pct, analysis.min_price_stop_pct,
                    analysis.max_price_stop_pct, str(plan.risk_floor_applied).lower(),
                    str(plan.risk_cap_applied).lower(),
                    position["account_equity_usdt"], position["margin_per_trade_usdt"],
                    position["notional_usdt"], position["quantity"], position["stop_loss_usdt"],
                    position["take_profit_usdt"], position["account_loss_pct"],
                    position["account_gain_pct"],
                    json.dumps(plan.score_parts, ensure_ascii=False, separators=(",", ":")),
                    "|".join(
                        f"{item['tf']}:{item['name']}:{item['status']}:P1={item['p1']}:P2={item['p2']}:P3={item['p3']}"
                        for item in plan.evidence.get("patterns_123", [])
                    ),
                ])
    return {
        "markdown": latest_md,
        "json": latest_json,
        "best_order": best_json,
        "best_order_text": best_txt,
        "all_plans": all_plans_csv,
        "timestamped_markdown": stamp_md,
        "timestamped_json": stamp_json,
        "tianci_v2_markdown": v2_md,
        "tianci_v2_json": v2_json,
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
