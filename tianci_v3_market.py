#!/usr/bin/env python3
"""Tianci V3 full-market, clear Telegram report (read-only).

Consumes the scanner's ``latest.json``.  The prominent score is the scanner's
V3 observation score (0-100).  V2 strict BTC/ETH status is kept as a separate
gate indicator and never used as the headline score.

Selection order: 4H-aligned observations first, then score and liquidity.  A
high raw-score countertrend coin is never called the preferred candidate.
No account access, no orders.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any

from crypto_radar.notify import send_telegram

HERE = Path(__file__).resolve().parent
SCHEMA = "tianci-v3-market/1.0"
PART_LABELS = (
    ("历史转折点与针头位置", "历史/针头"),
    ("流动性清扫与诱多诱空", "流动性"),
    ("4小时及1小时趋势结构", "4H/1H趋势"),
    ("ICT订单块与FVG缺口", "ICT"),
    ("成交量与MACD动能", "量价/动能"),
    ("道氏理论及K线形态", "道氏/K线"),
    ("斐波那契辅助验证", "Fib"),
)


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _fmt(value: Any, decimals: int = 8) -> str:
    number = _finite(value)
    if number is None:
        return "—"
    return format(number, f".{decimals}f").rstrip("0").rstrip(".")


def _price_like(value: float, reference: float) -> str:
    """Keep an entry band at readable price precision (at least 2 decimals)."""
    text = _fmt(reference)
    decimals = len(text.split(".")[1]) if "." in text else 0
    decimals = max(2, decimals)
    return format(float(value), f".{decimals}f").rstrip("0").rstrip(".")


def _pct(new: Any, old: Any) -> str:
    a, b = _finite(new), _finite(old)
    if a is None or b is None or b == 0:
        return "—"
    return f"{(a / b - 1) * 100:+.2f}%"


def _sort_aligned(data: dict[str, Any]) -> list[dict[str, Any]]:
    items = data.get("direction_aligned_top_details")
    if not isinstance(items, list):
        # Backwards-compatible fallback for artifacts produced before the
        # scanner started emitting full details of 4H-aligned candidates.
        items = [
            x for x in (data.get("top_details") or [])
            if (x.get("best_order") or {}).get("trend_aligned") is True
        ]
    clean = [
        x for x in items
        if isinstance(x, dict) and (x.get("best_order") or {}).get("trend_aligned") is True
    ]
    clean.sort(
        key=lambda x: (
            bool((x.get("best_order") or {}).get("gate_passed")),
            int(x.get("score") or 0),
            int(x.get("quote_volume_24h") or 0),
        ),
        reverse=True,
    )
    return clean


def _levels(detail: dict[str, Any], key: str) -> str:
    levels = detail.get(key) or []
    entry = (detail.get("best_order") or {}).get("entry")
    entry_text = _fmt(entry)
    decimals = len(entry_text.split(".")[1]) if "." in entry_text else 0
    decimals = max(2, decimals)
    prices: list[str] = []
    for item in levels:
        raw = _finite(item.get("price"))
        value = f"{raw:.{decimals}f}" if raw is not None else "—"
        if value not in prices:
            prices.append(value)
        if len(prices) == 2:
            break
    return " / ".join(prices) or "—"


def _score_line(detail: dict[str, Any]) -> str:
    parts = detail.get("score_parts") or (detail.get("best_order") or {}).get("score_parts") or {}
    values = []
    for key, short in PART_LABELS:
        if key in parts:
            values.append(f"{short}{int(parts[key])}")
    return " + ".join(values) + f" = {int(detail.get('score') or 0)}" if values else "—"


def _v2_line(data: dict[str, Any]) -> str:
    items = data.get("tianci_v2") or []
    if not isinstance(items, list) or not items:
        return "V2严格层（BTC/ETH）：本轮无复核"
    passed = [x for x in items if x.get("qualified") and x.get("selected")]
    if passed:
        winner = max(passed, key=lambda x: int((x.get("selected") or {}).get("score") or 0))
        row = winner.get("selected") or {}
        return (
            f"V2严格层（BTC/ETH）：{winner.get('symbol')} {row.get('name')} "
            f"{int(row.get('score', 0))}/100 通过（仍需实时守卫）"
        )
    return "V2严格层（BTC/ETH）：观望（均未通过全部V2硬条件）"


def _detail_map(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Collect every full-detail object available in the scan artifact."""
    details: dict[str, dict[str, Any]] = {}
    for key in ("top_details", "required_symbol_details", "direction_aligned_top_details"):
        for item in data.get(key) or []:
            if isinstance(item, dict) and item.get("symbol"):
                details.setdefault(str(item["symbol"]), item)
    return details


def select_three_details(data: dict[str, Any]) -> list[tuple[dict[str, Any], str]]:
    """Always ETH, BTC and the highest-scoring non-BTC/ETH full-market coin."""
    by_symbol = _detail_map(data)
    eth = by_symbol.get("ETHUSDT")
    btc = by_symbol.get("BTCUSDT")
    if eth is None or btc is None:
        raise ValueError("全市场快照缺少ETHUSDT/BTCUSDT的完整详情，无法生成固定三品种卡片")
    leaders = data.get("leaderboard_top50") or []
    alt: dict[str, Any] | None = None
    for item in leaders:
        symbol = str(item.get("symbol") or "")
        if symbol in {"BTCUSDT", "ETHUSDT"}:
            continue
        candidate = by_symbol.get(symbol)
        if candidate is not None:
            alt = candidate
            break
    if alt is None:
        # Defensive fallback for a malformed/old artifact.
        for symbol, candidate in by_symbol.items():
            if symbol not in {"BTCUSDT", "ETHUSDT"}:
                alt = candidate
                break
    if alt is None:
        raise ValueError("全市场快照没有非BTC/ETH的高分补充品种")
    return [(eth, "ETH固定"), (btc, "BTC固定"), (alt, "非ETH/BTC评分最高")]


def _month_day(now_cst: Any) -> str:
    text = str(now_cst or "")
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[5:7] + "/" + text[8:10]
    return "—"


def _flag(flag: bool) -> str:
    return "是" if flag else "否"


def build_strategy_card(
    detail: dict[str, Any], index: int, date_text: str, highlight: bool = False
) -> str:
    """One user-template strategy card plus layer evidence and gate warnings."""
    b = detail.get("best_order") or {}
    tfs = detail.get("timeframes") or {}
    t4, t1, t15, t5 = (tfs.get(x) or {} for x in ("4h", "1h", "15m", "5m"))
    pos = detail.get("position_management") or {}
    side = b.get("side")
    side_cn = "多" if side == "long" or b.get("direction") == 1 else "空"
    entry, stop = _finite(b.get("entry")), _finite(b.get("stop"))
    tp1 = _finite(b.get("tp1"))
    rr1 = _finite(b.get("rr1"))
    if entry is None or stop is None or tp1 is None:
        raise ValueError(f"{detail.get('symbol')}: 缺少入场/止损/止盈")
    risk = abs(entry - stop)
    tp2 = (entry + risk * 2.0) if side_cn == "多" else (entry - risk * 2.0)
    symbol = str(detail.get("symbol", "—"))
    base = symbol[:-4] if symbol.endswith("USDT") else symbol
    margin_pct = _finite(pos.get("margin_pct_of_equity"))
    leverage = _finite(pos.get("leverage"))
    margin_pct_text = _fmt(margin_pct) if margin_pct is not None else "1"
    leverage_text = _fmt(leverage) if leverage is not None else "—"
    margin = _finite(pos.get("margin_per_trade_usdt"))
    stop_usdt = _finite(pos.get("stop_loss_usdt"))
    tp1_usdt = _finite(pos.get("take_profit_usdt"))
    stop_roi = (stop_usdt / margin * 100.0) if (margin and stop_usdt is not None) else None
    tp1_roi = (tp1_usdt / margin * 100.0) if (margin and tp1_usdt is not None) else None
    tp2_roi = (abs(tp2 - entry) / entry * leverage * 100.0) if leverage and entry else None
    stop_roi_text = f"（保证金约-{abs(stop_roi):.1f}%）" if stop_roi is not None else ""
    tp_roi_text = (
        f"（保证金约{tp1_roi:+.1f}%|{tp2_roi:+.1f}%，毛利）"
        if tp1_roi is not None and tp2_roi is not None
        else ""
    )
    lines = [
        f"策略{index} {date_text}" + (" ★当前最高观察" if highlight else ""),
        f"[品种] {base}" + (" ★" if highlight else ""),
        "[风格] 短线",
        f"[方向] {side_cn}",
        "[模式] 易币全仓/分仓模式挂单",
        f"[入场位置] {_fmt(entry)}±1%（{_price_like(entry * 0.99, entry)}—{_price_like(entry * 1.01, entry)}）",
        f"[止损] {_fmt(stop)}{stop_roi_text}",
        f"[止盈] {_fmt(tp1)}|{_fmt(tp2)}{tp_roi_text}",
        f"[仓位] {margin_pct_text}%（{leverage_text}倍杠杆）",
        "优先第一止盈位，格局的记得减仓推保护",
        f"[评分] V3 {int(detail.get('score') or 0)}/100（{detail.get('status', '—')}）",
    ]
    gate_ok = bool(b.get("gate_passed"))
    lines.append("[执行状态] " + ("已过全部硬门槛" if gate_ok else "未过全部硬门槛，仅观察"))
    lines += [
        "",
        f"4H方向：{t4.get('label', '—')}（bias {float(t4.get('bias', 0)):+.2f}）｜{t4.get('structure', '—')}",
        f"1H结构：{t1.get('structure', '—')}｜压力 {_levels(detail, 'levels_above')}｜支撑 {_levels(detail, 'levels_below')}",
    ]
    t15_low, t15_high, t15_close = (_finite(t15.get(x)) for x in ("range_low", "range_high", "close"))
    if None not in (t15_low, t15_high, t15_close) and t15_high != t15_low:  # type: ignore[operator]
        t15_pos = (t15_close - t15_low) / (t15_high - t15_low) * 100.0  # type: ignore[operator]
        range_text = f"{_fmt(t15_low)}—{_fmt(t15_high)}｜位置 {t15_pos:.0f}%"
    else:
        range_text = "—"
    lines += [
        f"15M区间：{range_text}｜{t15.get('label', '—')}",
        f"5M位置：{t5.get('label', '—')}",
        "",
        f"触发：{b.get('trigger', '—')}",
    ]
    inval = _finite(b.get("invalidation_price"))
    if inval is not None:
        lose = "跌破" if side_cn == "多" else "站上"
        lines.append(f"失效：15M收盘{lose} {_fmt(inval)} 取消，不反手")
    if not gate_ok:
        lines.append("未过硬门槛：")
        for reason in (b.get("gate_reasons") or [])[:4]:
            lines.append("• " + str(reason))
    lines.append("评分拆解：" + _score_line(detail))
    if pos:
        lines.append(
            f"仓位参考：单次保证金{_fmt(pos.get('margin_per_trade_usdt'), 2)}U × "
            f"{leverage_text}x = 名义{_fmt(pos.get('notional_usdt'), 2)}U｜"
            f"止损{_fmt(pos.get('stop_loss_usdt'), 2)}U｜止盈{_fmt(pos.get('take_profit_usdt'), 2)}U"
        )
    return "\n".join(lines)


def build_market_summary(data: dict[str, Any]) -> dict[str, Any]:
    meta = data.get("meta") or {}
    selected = select_three_details(data)
    items = []
    for detail, role in selected:
        b = detail.get("best_order") or {}
        items.append(
            {
                "symbol": detail.get("symbol"),
                "role": role,
                "score": detail.get("score"),
                "kind": b.get("kind"),
                "side": b.get("side"),
                "entry": b.get("entry"),
                "stop": b.get("stop"),
                "tp1": b.get("tp1"),
                "gate_passed": b.get("gate_passed"),
            }
        )
    highest = max(selected, key=lambda item: int(item[0].get("score") or 0))[0]
    return {
        "schema": SCHEMA,
        "now_cst": meta.get("now_cst"),
        "provider": meta.get("provider") or meta.get("exchange"),
        "analyzed": meta.get("analyzed"),
        "eligible": meta.get("eligible"),
        "selected": items,
        "highest": {
            "symbol": highest.get("symbol"),
            "score": highest.get("score"),
            "gate_passed": (highest.get("best_order") or {}).get("gate_passed"),
        },
        "v2": _v2_line(data),
    }


def build_market_message(data: dict[str, Any]) -> str:
    """Three full strategy cards: ETH + BTC + highest-scoring other coin."""
    meta = data.get("meta") or {}
    provider = str(meta.get("provider") or meta.get("exchange") or "—").upper()
    selected = select_three_details(data)
    date_text = _month_day(meta.get("now_cst"))
    alt = selected[2][0]
    alt_score = alt.get("score", "—")
    highest_index = max(range(len(selected)), key=lambda i: int(selected[i][0].get("score") or 0))
    highest, _ = selected[highest_index]
    highest_gate = bool((highest.get("best_order") or {}).get("gate_passed"))
    lines = [
        "天赐 V3｜全市场扫描｜ETH＋BTC＋高分补充",
        f"{meta.get('now_cst', '—')}｜{provider}｜全市场{meta.get('analyzed', '—')}只｜评优池{meta.get('eligible', '—')}只",
        f"本次3个品种：ETH、BTC（固定）＋{alt.get('symbol', '—')}（非ETH/BTC最高分 {alt_score}）",
        f"★当前最高观察：{highest.get('symbol', '—')} {highest.get('score', '—')}/100"
        + ("（已过全部硬门槛）" if highest_gate else "（未过全部硬门槛，仅观察）"),
        "保证金%是杠杆放大的毛利，未扣手续费/资金费/滑点/强平；TP2按2R参考。",
        "未过硬门槛只观察，触发前不直接进场。",
        "",
    ]
    for i, (detail, role) in enumerate(selected, 1):
        lines.extend(
            build_strategy_card(detail, i, date_text, highlight=(i == highest_index + 1)).splitlines()
        )
        lines.append("")
    lines += [
        _v2_line(data),
        "[以上策略，仅供参考，不构成投资建议，操作带止盈止损+严格仓位管理]",
    ]
    return "\n".join(lines)[:4090]


def _load_state(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    target = Path(path)
    if not target.is_file():
        return {}
    try:
        value = json.loads(target.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _save_state(path: str | Path, state: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)


def push_due(state: dict[str, Any] | None, now_ms: int, report_minutes: int = 15) -> tuple[bool, dict[str, Any]]:
    old = dict(state or {})
    slot = now_ms // (report_minutes * 60_000) if report_minutes > 0 else None
    due = False
    if slot is not None and old.get("last_slot") != slot:
        last = _finite(old.get("last_sent_ms"))
        gap_ok = last is None or now_ms - int(last) >= report_minutes * 60_000 or now_ms < int(last)
        if gap_ok:
            due = True
            old["last_slot"] = slot
            old["last_sent_ms"] = int(now_ms)
    old["last_checked_ms"] = int(now_ms)
    return due, old


def run(
    source: str | Path,
    output_dir: str | Path | None = None,
    notify: str = "none",
    state_file: str | Path | None = None,
    report_minutes: int = 15,
    now_ms: int | None = None,
    force: bool = False,
) -> dict[str, Any]:
    data = json.loads(Path(source).read_text(encoding="utf-8"))
    message = build_market_message(data)
    summary = build_market_summary(data)
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    state = _load_state(state_file)
    due, next_state = push_due(state, now, report_minutes)
    sent = False
    if notify == "telegram" and (due or force):
        if not send_telegram(message):
            raise RuntimeError("Telegram 未配置")
        sent = True
        if force and not due:
            if report_minutes > 0:
                next_state["last_slot"] = now // (report_minutes * 60_000)
            next_state["last_sent_ms"] = now
    if output_dir is not None:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "v3_market_latest.md").write_text(message + "\n", encoding="utf-8")
        (out / "v3_market_latest_telegram.txt").write_text(message + "\n", encoding="utf-8")
        (out / "v3_market_latest.json").write_text(
            json.dumps({"summary": summary, "message": message, "sent": sent}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    if notify == "telegram" and state_file is not None and (sent or not due):
        _save_state(state_file, next_state)
    return {"message": message, "summary": summary, "due": due, "sent": sent, "state": next_state}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="天赐 V3 全市场多周期卡片（只读）")
    parser.add_argument("--from-json", required=True)
    parser.add_argument("--output-dir")
    parser.add_argument("--notify", choices=["none", "telegram"], default="none")
    parser.add_argument("--state-file")
    parser.add_argument("--report-minutes", type=int, default=15)
    parser.add_argument("--force", action="store_true", help="仅手动：忽略15分钟去重，立即发送")
    args = parser.parse_args(argv)
    try:
        result = run(
            args.from_json, args.output_dir, args.notify, args.state_file,
            args.report_minutes, force=args.force,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"V3_MARKET_ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    selected = [x.get("symbol") for x in (result["summary"].get("selected") or [])]
    print(f"v3_market due={result['due']} sent={result['sent']} selected={selected}")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    raise SystemExit(main())
