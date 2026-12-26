"""Read AiCoin's public liquidation-heatmap pages without API credentials.

AiCoin's paid OpenAPI map endpoint requires futures:LIQUIDATION_MAP.  Its
public /liquidation-heatmap/<coin> pages, however, server-render the key
liquidation rails: the top eight estimated-liquidation buckets above and below
spot within +/-8%, for each covered venue.  We parse those published figures
and keep the venue, page price, coverage and scope.  This is a key-level
rail snapshot, NOT the complete time x price heat-map matrix.
"""
from __future__ import annotations

import json
import re
import ssl
import urllib.request
from datetime import datetime, timezone
from typing import Any


PAGE = "https://www.aicoin.com/zh-Hans/liquidation-heatmap/{coin}"


def parse_heatmap_html(html: str, symbol: str, preferred_venue: str = "okx") -> dict[str, Any]:
    chunks: list[str] = []
    for match in re.finditer(r"self\.__next_f\.push\((\[.*?\])\)</script>", html, re.S):
        try:
            value = json.loads(match.group(1))
        except (ValueError, TypeError):
            continue
        if value and value[0] == 1 and isinstance(value[1], str):
            chunks.append(value[1])
    flight = "".join(chunks)
    marker = '"sources":[{"value":'
    idx = flight.find(marker)
    if idx < 0:
        raise ValueError("AiCoin页面未找到清算关键档数据（可能该币不受支持或页面结构变更）")
    sources, _ = json.JSONDecoder().raw_decode(flight[idx + len('"sources":'):])
    if not isinstance(sources, list) or not sources:
        raise ValueError("AiCoin页面sources为空")
    venues: list[dict[str, Any]] = []
    for raw in sources:
        rail = raw.get("rail") or {}
        if not rail.get("price"):
            continue
        def buckets(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
            out = []
            for x in items or []:
                try:
                    out.append({"low": float(x["v0"]), "high": float(x["v1"]),
                                "usd": float(x["usd"]), "distance_pct": float(x["dist"]) * 100.0})
                except (KeyError, TypeError, ValueError):
                    continue
            return out
        venues.append({
            "venue": str(raw.get("value") or ""), "label": str(raw.get("label") or ""),
            "pair": str(raw.get("pair") or ""), "price": float(rail["price"]),
            "above_short_liquidation": buckets(rail.get("above")),
            "below_long_liquidation": buckets(rail.get("below")),
            "sum_above_usd": float(rail.get("sumAbove") or 0.0),
            "sum_below_usd": float(rail.get("sumBelow") or 0.0),
            "scope": str(raw.get("scope") or ""), "cell": str(raw.get("cell") or ""),
        })
    if not venues:
        raise ValueError("AiCoin页面没有可解析的清算档位")
    wanted = preferred_venue.lower()
    selected = next((v for v in venues if v["venue"].lower() == wanted), venues[0])
    return {
        "source": "AiCoin公开清算热力图页面（SSR关键清算档）", "url": PAGE.format(coin=symbol.lower()),
        "fetched_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "symbol": symbol.upper(), "available": True, "venues": venues, "selected": selected,
        "preferred_venue_match": selected["venue"].lower() == wanted,
        "note": "AiCoin页面公开的现价上下8%内、按0.2%分档各取估算清算金额最大8档；不是完整时间×价格热力矩阵。"
                "链上Hyperliquid为强平价，币安/OKX为10/25/50/100倍估算；不同venue不可直接混加。",
    }


def fetch_liquidation_rail(symbol: str, preferred_venue: str = "okx", timeout: int = 12) -> dict[str, Any]:
    coin = symbol.upper().removesuffix("USDT")
    url = PAGE.format(coin=coin.lower())
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (crypto-radar research)"})
        with urllib.request.urlopen(req, timeout=timeout, context=ssl._create_unverified_context()) as resp:
            html = resp.read().decode("utf-8", "replace")
        return parse_heatmap_html(html, coin, preferred_venue)
    except Exception as exc:
        return {"source": "AiCoin公开清算热力图页面", "url": url, "symbol": coin, "available": False,
                "note": f"未取得：{type(exc).__name__}: {str(exc)[:140]}"}


def selected_summary(data: dict[str, Any] | None) -> str:
    if not data or not data.get("available"):
        return "AiCoin清算关键档缺失，不能据此确认/否决。"
    s = data["selected"]
    up = s["above_short_liquidation"][:2]
    down = s["below_long_liquidation"][:2]
    def money(value: float) -> str:
        if value >= 1_000_000:
            return f"${value / 1_000_000:.2f}M"
        if value >= 1_000:
            return f"${value / 1_000:.1f}K"
        return f"${value:,.0f}"
    fmt = lambda xs: "、".join(f"{x['low']:g}–{x['high']:g}（{money(x['usd'])}）" for x in xs) or "无"
    return (f"AiCoin {s['scope']}：上方空单清算重点 {fmt(up)}；下方多单清算重点 {fmt(down)}。"
            f"源venue={s['venue']}，页面价{s['price']:g}；{data['note']}")
