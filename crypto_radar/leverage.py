from __future__ import annotations

"""Official EasiCoin per-symbol futures leverage lookup.

EasiCoin publishes the single-position maximum leverage for each USDT
perpetual as ``spPosMaxLeverageE2 / 100``.  We fetch that public catalogue
for every scan and fall back to the bundled snapshot if the website is
unreachable from the runner.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import urllib.request


EASICOIN_API_URL = "https://www.easicoin.io/mapi/trade/public/v1/market/dynamic_symbol"
EASICOIN_SOURCE_URL = "https://www.easicoin.io/en-US/trading-data/split-symbol-params"
SNAPSHOT_PATH = Path(__file__).with_name("easicoin_leverage.json")


@dataclass(frozen=True)
class LeverageBook:
    symbols: dict[str, float]
    source: str
    source_url: str
    api_url: str
    as_of: str
    field: str = "spPosMaxLeverageE2/100"
    live: bool = True


def parse_easicoin_payload(payload: dict, live: bool = True) -> LeverageBook:
    """Convert the official dynamic-symbol payload into {symbol: max leverage}."""
    data = payload.get("data") or {}
    rows = data.get("LinearPerpetual") or []
    symbols: dict[str, float] = {}
    for item in rows:
        if item.get("contractStatus") != "Trading" or item.get("quoteCurrency") != "USDT":
            continue
        name = str(item.get("symbolName") or item.get("symbolAlias") or "").strip().upper()
        raw = item.get("spPosMaxLeverageE2") or item.get("maxLeverageE2")
        try:
            leverage = float(raw) / 100.0
        except (TypeError, ValueError):
            continue
        if name and leverage > 0:
            symbols[name] = leverage
    if not symbols:
        raise ValueError("EasiCoin returned no trading USDT perpetual leverage parameters")
    ms = payload.get("time")
    as_of = (
        datetime.fromtimestamp(float(ms) / 1000.0, timezone.utc).isoformat(timespec="seconds")
        if ms else datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    return LeverageBook(
        symbols=symbols,
        source="EasiCoin 官方合约分仓参数",
        source_url=EASICOIN_SOURCE_URL,
        api_url=EASICOIN_API_URL,
        as_of=as_of,
        live=live,
    )


def fetch_easicoin_leverage(timeout: float = 20.0) -> LeverageBook:
    req = urllib.request.Request(
        EASICOIN_API_URL,
        headers={
            "User-Agent": "Mozilla/5.0 crypto-radar-cli/1.2",
            "Accept": "application/json",
            "platform": "pc",
            "Referer": EASICOIN_SOURCE_URL,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("code") != 0:
        raise ValueError(f"EasiCoin dynamic_symbol failed: {payload.get('message')}")
    return parse_easicoin_payload(payload, live=True)


def load_easicoin_leverage(timeout: float = 20.0, fetch_live: bool = True) -> LeverageBook:
    if fetch_live:
        try:
            return fetch_easicoin_leverage(timeout=timeout)
        except Exception as exc:
            print(f"[leverage] EasiCoin live leverage unavailable ({type(exc).__name__}: {exc}); using bundled official snapshot.", flush=True)
    raw = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    return LeverageBook(
        symbols={str(k).upper(): float(v) for k, v in raw["symbols"].items()},
        source=str(raw.get("source") or "EasiCoin official snapshot"),
        source_url=str(raw.get("source_url") or EASICOIN_SOURCE_URL),
        api_url=str(raw.get("api_url") or EASICOIN_API_URL),
        as_of=str(raw.get("as_of_utc") or "unknown"),
        field=str(raw.get("leverage_field") or "spPosMaxLeverageE2/100"),
        live=False,
    )
