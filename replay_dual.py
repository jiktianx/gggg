#!/usr/bin/env python3
"""Point-in-time dual-venue replay for the strict V2 layer (read-only).

Every evaluation slices the four timeframes to bars closed at that 15-minute
boundary.  It does not consult future bars, radar score, orders or Telegram.
Historical funding is not in the source data, so funding_rate=None is used;
that is the explicit V2 missing-input rule (zero points), not a fabricated 0%.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tianci_v3 as v3  # noqa: E402
from crypto_radar.exchange import (  # noqa: E402
    DEFAULT_LIMITS,
    TIMEFRAMES,
    BinanceFutures,
    fetch_symbol_frames,
)
from crypto_radar.models import Candle  # noqa: E402
from crypto_radar.v2 import evaluate_tianci_v2  # noqa: E402

OKX_INST = {"BTCUSDT": "BTC-USDT-SWAP", "ETHUSDT": "ETH-USDT-SWAP"}
OKX_BAR = {"4h": "4H", "1h": "1H", "15m": "15m", "5m": "5m"}
STEP_MS = {"4h": 4 * 60 * 60_000, "1h": 60 * 60_000, "15m": 15 * 60_000, "5m": 5 * 60_000}
OKX_FETCH = {"4h": 200, "1h": 300, "15m": 400, "5m": 600}


def _http_json(url: str, timeout: float = 25.0) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 tianci-v3-audit"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_okx_history(symbol: str, now_ms: int) -> dict[str, list[Candle]]:
    inst = OKX_INST[symbol]
    out: dict[str, list[Candle]] = {}
    for tf in TIMEFRAMES:
        target = OKX_FETCH[tf]
        by_time: dict[int, Candle] = {}
        after: int | None = None
        for _page in range(12):
            if len(by_time) >= target:
                break
            params = {"instId": inst, "bar": OKX_BAR[tf], "limit": "100"}
            if after is not None:
                params["after"] = str(after)
            url = "https://www.okx.com/api/v5/market/history-candles?" + urllib.parse.urlencode(params)
            body = _http_json(url)
            if str(body.get("code")) != "0":
                raise RuntimeError(f"OKX {inst} {tf}: {body.get('code')} {body.get('msg')}")
            rows = body.get("data") or []
            if not rows:
                break
            for row in rows:
                try:
                    open_time = int(row[0])
                    if str(row[8]) != "1":
                        continue
                    open_, high, low, close = map(float, row[1:5])
                    volume = float(row[6])
                    quote_volume = float(row[7])
                    close_time = open_time + STEP_MS[tf] - 1
                    if close_time >= now_ms or open_time in by_time:
                        continue
                    by_time[open_time] = Candle(
                        open_time=open_time,
                        open=open_,
                        high=high,
                        low=low,
                        close=close,
                        volume=volume,
                        close_time=close_time,
                        quote_volume=quote_volume,
                        trades=0,
                        taker_buy_base=volume * 0.5,
                        taker_buy_quote=quote_volume * 0.5,
                    )
                except (ValueError, TypeError, IndexError):
                    continue
            after = min(int(row[0]) for row in rows) - 1
            if after < 0:
                break
            time.sleep(0.03)
        out[tf] = sorted(by_time.values(), key=lambda candle: candle.open_time)
    return out


def fetch_binance_history(client: BinanceFutures, symbol: str, now_ms: int) -> dict[str, list[Candle]]:
    out: dict[str, list[Candle]] = {}
    for tf in TIMEFRAMES:
        bars = client.klines(symbol, tf, limit=1500)
        out[tf] = sorted((bar for bar in bars if bar.close_time < now_ms), key=lambda bar: bar.open_time)
    return out


def _slice(frames: dict[str, list[Candle]], cut: int) -> dict[str, list[Candle]]:
    return {
        tf: [bar for bar in frames[tf] if bar.close_time < cut][-DEFAULT_LIMITS[tf]:]
        for tf in TIMEFRAMES
    }


def run(timestamps: int = 81, output_dir: Path | None = None) -> dict[str, Any]:
    binance = BinanceFutures(timeout=30.0)
    now_ms = int(binance.server_time())
    symbols = ["BTCUSDT", "ETHUSDT"]
    histories: dict[str, dict[str, dict[str, list[Candle]]]] = {"binance": {}, "okx": {}}
    for symbol in symbols:
        histories["binance"][symbol] = fetch_binance_history(binance, symbol, now_ms)
        histories["okx"][symbol] = fetch_okx_history(symbol, now_ms)

    reference = histories["binance"]["BTCUSDT"]["15m"]
    cuts = [bar.close_time + 1 for bar in reference if bar.close_time + 1 <= now_ms][-timestamps:]
    if not cuts:
        raise RuntimeError("没有可用的历史收盘边界")

    by_exchange: dict[str, dict[str, Any]] = {}
    stage_by_exchange: dict[str, dict[str, int]] = {}
    reason_counts: Counter[str] = Counter()
    qualified_signals: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    per_time: list[dict[str, Any]] = []
    totals = Counter()

    for exchange in ("binance", "okx"):
        counts: Counter[str] = Counter()
        stages: Counter[int] = Counter()
        for cut in cuts:
            time_record = {"cut_cst": v3.iso_cst(cut), "cut_ms": cut, "symbols": {}}
            for symbol in symbols:
                frames = _slice(histories[exchange][symbol], cut)
                missing = [
                    tf for tf in TIMEFRAMES if len(frames[tf]) < DEFAULT_LIMITS[tf]
                ]
                if missing:
                    errors.append(
                        {
                            "exchange": exchange,
                            "symbol": symbol,
                            "cut_cst": v3.iso_cst(cut),
                            "reason": "窗口不足: " + ",".join(missing),
                        }
                    )
                    time_record["symbols"][symbol] = {"valid": False, "reason": "窗口不足"}
                    continue
                result = evaluate_tianci_v2(
                    symbol=symbol,
                    base=v3.SYMBOLS[symbol],
                    frames=frames,
                    funding_rate=None,
                    as_of_ms=cut,
                    provider=exchange,
                )
                counts["evaluations"] += 1
                if not result.get("valid"):
                    errors.append(
                        {
                            "exchange": exchange,
                            "symbol": symbol,
                            "cut_cst": v3.iso_cst(cut),
                            "reason": ";".join(result.get("errors") or [])[:300],
                        }
                    )
                rows = result.get("rows") or []
                counts["candidate_rows"] += len(rows)
                for row in rows:
                    if "entry" not in row:
                        continue
                    counts["rows_with_entry"] += 1
                    stage = int(row.get("stage") or 0)
                    stages[stage] += 1
                    if stage == 3:
                        counts["stage3"] += 1
                    for reason in row.get("why") or []:
                        reason_counts[reason] += 1
                selected = result.get("selected")
                if result.get("qualified") and selected:
                    qualified_signals.append(
                        {
                            "exchange": exchange,
                            "cut_cst": v3.iso_cst(cut),
                            "cut_ms": cut,
                            "symbol": symbol,
                            "name": selected.get("name"),
                            "entry": selected.get("entry"),
                            "stop": selected.get("stop"),
                            "tp1": selected.get("tp1"),
                            "tp2": selected.get("tp2"),
                            "score": selected.get("score"),
                        }
                    )
                best = result.get("best") or {}
                time_record["symbols"][symbol] = {
                    "valid": result.get("valid"),
                    "best_score": best.get("score"),
                    "best_name": best.get("name"),
                    "best_stage": best.get("stage"),
                    "qualified": bool(result.get("qualified")),
                }
            per_time.append(time_record)
        by_exchange[exchange] = {"evaluations": counts["evaluations"], "candidate_rows": counts["candidate_rows"],
                                 "rows_with_entry": counts["rows_with_entry"], "stage3": counts["stage3"],
                                 "qualified": sum(1 for item in qualified_signals if item["exchange"] == exchange),
                                 "errors": sum(1 for item in errors if item["exchange"] == exchange)}
        stage_by_exchange[exchange] = {str(k): v for k, v in sorted(stages.items())}
        for key, value in counts.items():
            totals[key] += value

    result = {
        "schema": "tianci-v3-audit-replay/1.0",
        "generated_at_cst": v3.iso_cst(now_ms),
        "exchanges": ["binance", "okx"],
        "symbols": symbols,
        "timestamps": len(cuts),
        "time_range_cst": [v3.iso_cst(cuts[0]), v3.iso_cst(cuts[-1])],
        "window_limits": DEFAULT_LIMITS,
        "counts": {
            "evaluations": totals["evaluations"],
            "candidate_rows": totals["candidate_rows"],
            "rows_with_entry": totals["rows_with_entry"],
            "stage3": totals["stage3"],
            "qualified": len(qualified_signals),
            "errors": len(errors),
        },
        "by_exchange": by_exchange,
        "stage_counts_by_exchange": stage_by_exchange,
        "reason_counts": dict(reason_counts.most_common()),
        "qualified_signals": qualified_signals,
        "errors": errors[:100],
        "per_time": per_time,
        "limitations": [
            "规则回放，不是收益/胜率回测：未模拟成交、手续费、滑点、强平和实时守卫。",
            "历史资金费率未接入，按 V2 缺失规则记 0；OKX 的 OI/CVD 也按原基准缺失。",
            "使用用户最新窗口 150/200/250/300，原 V2 标准窗口为每周期120–200根，故称适配版。",
            "两所价格、资金费和成交可能有微差；共用 Binance BTC 15m 的收盘边界。",
            "只覆盖 BTC/ETH，因为严格V2固定点差只定义了这两个标的。",
        ],
    }
    if output_dir is not None:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "replay_dual.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (output_dir / "replay_dual.md").write_text(render_md(result), encoding="utf-8")
    return result


def render_md(result: dict[str, Any]) -> str:
    counts = result["counts"]
    lines = [
        "# 天赐 V3 · 独立双所历史回放",
        "",
        f"**生成时间：** {result['generated_at_cst']}　｜　**区间：** {result['time_range_cst'][0]} → {result['time_range_cst'][1]}　｜　**步长：** 15分钟已收盘边界",
        "",
        "> 只读、逐时点切片；每个时点只使用当时已收盘的4H/1H/15M/5M。没有使用未来K线、雷达评分或真实账户。",
        "",
        "## 漏斗",
        "",
        "| 指标 | 数量 |",
        "|---|---:|",
        f"| 交易所 | 2 |",
        f"| 每所时点数 | {result['timestamps']} |",
        f"| 总评估 | {counts['evaluations']} |",
        f"| 候选记录（4候选/标的/时点/所） | {counts['candidate_rows']} |",
        f"| 有结构位候选 | {counts['rows_with_entry']} |",
        f"| 走完清扫→收回→首次5M复测（stage3） | {counts['stage3']} |",
        f"| 通过全部硬条件、进入提醒队列 | {counts['qualified']} |",
        f"| 数据错误 | {counts['errors']} |",
        "",
        "| 交易所 | 评估 | 候选 | 有结构位 | stage3 | 合格 | 错误 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for exchange, stat in result["by_exchange"].items():
        lines.append(
            f"| {exchange} | {stat['evaluations']} | {stat['candidate_rows']} | {stat['rows_with_entry']} | "
            f"{stat['stage3']} | {stat['qualified']} | {stat['errors']} |"
        )
    lines += ["", "**各所候选阶段：**"]
    for exchange, stages in result["stage_counts_by_exchange"].items():
        lines.append(f"- {exchange}: " + "，".join(f"stage {k}={v}" for k, v in stages.items()))
    lines += ["", "## 淘汰原因（前15）", "", "| 原因 | 次数 |", "|---|---:|"]
    for reason, count in list(result["reason_counts"].items())[:15]:
        lines.append(f"| {reason} | {count} |")
    lines += ["", "## 合格信号", ""]
    if result["qualified_signals"]:
        lines += ["| 交易所 | 时点 | 标的 | 方案 | 入场 | 止损 | TP1 | TP2 | 分 |", "|---|---|---|---|---:|---:|---:|---:|---:|"]
        for item in result["qualified_signals"][:30]:
            lines.append(
                f"| {item['exchange']} | {item['cut_cst']} | {item['symbol']} | {item['name']} | "
                f"{item['entry']} | {item['stop']} | {item['tp1']} | {item['tp2']} | {item['score']} |"
            )
    else:
        lines.append("无。")
    if result.get("errors"):
        lines += ["", "## 错误样本", ""] + [f"- {item}" for item in result["errors"][:10]]
    lines += ["", "## 边界", ""] + [f"- {item}" for item in result["limitations"]]
    lines += ["", "> 规则分是规则匹配度，不是胜率；回放计数不代表未来表现，不构成投资建议。", ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--timestamps", type=int, default=81)
    parser.add_argument("--output-dir", default=str(HERE / "reports"))
    args = parser.parse_args()
    result = run(args.timestamps, Path(args.output_dir))
    print(json.dumps({"counts": result["counts"], "by_exchange": result["by_exchange"]}, ensure_ascii=False))
    print("report:", Path(args.output_dir) / "replay_dual.md")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    raise SystemExit(main())
