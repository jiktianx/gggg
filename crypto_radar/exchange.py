from __future__ import annotations

import http.client
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Iterable

from .models import Candle


class ExchangeError(RuntimeError):
    pass


INTERVALS = {"4h": 240, "1h": 60, "15m": 15, "5m": 5}
TIMEFRAMES = list(INTERVALS)


class WeightLimiter:
    """Sliding-window guard for Binance's request-weight budget."""

    def __init__(self, limit: int = 2200, window: float = 60.0):
        self.limit = limit
        self.window = window
        self.events: deque[tuple[float, int]] = deque()
        self.used = 0
        self.lock = threading.Lock()

    def acquire(self, weight: int) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                while self.events and now - self.events[0][0] >= self.window:
                    _, old = self.events.popleft()
                    self.used -= old
                if self.used + weight <= self.limit:
                    self.events.append((now, weight))
                    self.used += weight
                    return
                wait = self.window - (now - self.events[0][0]) + 0.15
            time.sleep(max(0.1, wait))


class RequestWindowLimiter:
    """Sliding-window limiter for APIs whose documentation uses request count."""

    def __init__(self, max_calls: int = 18, window: float = 2.0):
        self.max_calls = max_calls
        self.window = window
        self.events: deque[float] = deque()
        self.lock = threading.Lock()

    def acquire(self) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                while self.events and now - self.events[0] >= self.window:
                    self.events.popleft()
                if len(self.events) < self.max_calls:
                    self.events.append(now)
                    return
                wait = self.window - (now - self.events[0]) + 0.02
            time.sleep(max(0.01, wait))


class BinanceFutures:
    """Small, dependency-free Binance USDⓈ-M public market-data client."""

    provider = "binance"
    display_name = "Binance USDⓈ-M Futures"

    def __init__(self, base_url: str = "https://fapi.binance.com", timeout: float = 20.0, max_weight: int = 2200):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.limiter = WeightLimiter(limit=max_weight)
        self._headers = {"User-Agent": "crypto-radar-cli/1.0", "Accept": "application/json"}

    def _get(self, path: str, params: dict[str, Any] | None = None, weight: int = 1) -> Any:
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        attempts = 0
        while True:
            attempts += 1
            self.limiter.acquire(weight)
            req = urllib.request.Request(url, headers=self._headers)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read()
                    return json.loads(raw.decode("utf-8"))
            except urllib.error.HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode("utf-8", "replace")[:500]
                except Exception:
                    pass
                if exc.code in (429, 418):
                    retry_after = exc.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else 5.0 * attempts
                    if attempts <= 4:
                        time.sleep(min(delay, 60.0))
                        continue
                raise ExchangeError(f"HTTP {exc.code} {path}: {body}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as exc:
                if attempts <= 3:
                    time.sleep(0.5 * attempts)
                    continue
                raise ExchangeError(f"Network error {path}: {exc}") from exc

    def server_time(self) -> int:
        data = self._get("/fapi/v1/time", weight=1)
        return int(data["serverTime"])

    def exchange_info(self) -> dict[str, Any]:
        return self._get("/fapi/v1/exchangeInfo", weight=1)

    def ticker_24h(self) -> dict[str, dict[str, Any]]:
        data = self._get("/fapi/v1/ticker/24hr", weight=40)
        return {x["symbol"]: x for x in data}

    def premium_index(self) -> dict[str, dict[str, Any]]:
        data = self._get("/fapi/v1/premiumIndex", weight=10)
        return {x["symbol"]: x for x in data}

    def klines(self, symbol: str, interval: str, limit: int = 100, end_time: int | None = None) -> list[Candle]:
        params: dict[str, Any] = {"symbol": symbol, "interval": interval, "limit": limit}
        if end_time is not None:
            params["endTime"] = end_time
        # For limit <= 100 the public endpoint's weight is 1.
        weight = 1 if limit <= 100 else 2 if limit <= 500 else 5
        raw = self._get("/fapi/v1/klines", params, weight=weight)
        out: list[Candle] = []
        for x in raw:
            try:
                out.append(
                    Candle(
                        open_time=int(x[0]),
                        open=float(x[1]),
                        high=float(x[2]),
                        low=float(x[3]),
                        close=float(x[4]),
                        volume=float(x[5]),
                        close_time=int(x[6]),
                        quote_volume=float(x[7]),
                        trades=int(x[8]),
                        taker_buy_base=float(x[9]),
                        taker_buy_quote=float(x[10]),
                    )
                )
            except (ValueError, TypeError, IndexError):
                continue
        return out

    def open_interest(self, symbol: str) -> float | None:
        try:
            data = self._get("/fapi/v1/openInterest", {"symbol": symbol}, weight=1)
            return float(data["openInterest"])
        except Exception:
            return None

    def open_interest_history(self, symbol: str, period: str = "5m", limit: int = 12) -> list[dict[str, Any]]:
        try:
            data = self._get(
                "/futures/data/openInterestHist",
                {"symbol": symbol, "period": period, "limit": limit},
                weight=1,
            )
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def long_short_ratio(self, symbol: str, period: str = "5m", limit: int = 6) -> list[dict[str, Any]]:
        try:
            data = self._get(
                "/futures/data/globalLongShortAccountRatio",
                {"symbol": symbol, "period": period, "limit": limit},
                weight=1,
            )
            return data if isinstance(data, list) else []
        except Exception:
            return []


class OKXFutures:
    """Public OKX USDT linear perpetual adapter with the same market-data surface.

    OKX is the automatic fallback when Binance rejects a cloud runner's region
    with HTTP 451. OKX candles do not expose taker-buy volume, so that proxy is
    neutral-filled (50/50) by the adapter; the report marks it as unavailable.
    """

    provider = "okx"
    display_name = "OKX USDT SWAP"

    def __init__(self, base_url: str = "https://www.okx.com/api/v5", timeout: float = 20.0, max_calls: int = 18, window: float = 2.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.rate = RequestWindowLimiter(max_calls=max_calls, window=window)
        self._headers = {"User-Agent": "Mozilla/5.0 crypto-radar-cli/1.0", "Accept": "application/json"}
        self._symbol_to_inst: dict[str, str] = {}
        self._inst_to_symbol: dict[str, str] = {}

    def _get(self, path: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        attempts = 0
        while True:
            attempts += 1
            self.rate.acquire()
            req = urllib.request.Request(url, headers=self._headers)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                if str(body.get("code", "")) != "0":
                    raise ExchangeError(f"OKX error {body.get('code')}: {str(body.get('msg', ''))[:200]}")
                data = body.get("data", [])
                return data if isinstance(data, list) else []
            except urllib.error.HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode("utf-8", "replace")[:300]
                except Exception:
                    pass
                if exc.code == 429 and attempts <= 4:
                    time.sleep(min(2.0 * attempts, 10.0))
                    continue
                raise ExchangeError(f"HTTP {exc.code} {path}: {body}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as exc:
                if attempts <= 3:
                    time.sleep(0.5 * attempts)
                    continue
                raise ExchangeError(f"Network error {path}: {exc}") from exc

    def server_time(self) -> int:
        data = self._get("/public/time")
        if not data:
            raise ExchangeError("OKX /public/time returned no data")
        return int(data[0]["ts"])

    def exchange_info(self) -> dict[str, Any]:
        rows = self._get("/public/instruments", {"instType": "SWAP"})
        out: list[dict[str, Any]] = []
        symbol_to_inst: dict[str, str] = {}
        inst_to_symbol: dict[str, str] = {}
        for x in rows:
            # OKX instCategory: 1=crypto, 3=tokenised equities, 4=commodities.
            # This scanner is for crypto only, so the fallback must exclude
            # stock/commodity swaps that share the same USDT linear format.
            if (
                x.get("settleCcy") != "USDT"
                or x.get("ctType") != "linear"
                or x.get("state") != "live"
                or str(x.get("instCategory")) != "1"
            ):
                continue
            inst = x.get("instId", "")
            suffix = "-USDT-SWAP"
            if not inst.endswith(suffix):
                continue
            base = inst[: -len(suffix)]
            symbol = base.upper() + "USDT"
            symbol_to_inst[symbol] = inst
            inst_to_symbol[inst] = symbol
            out.append(
                {
                    "symbol": symbol,
                    "baseAsset": base.upper(),
                    "quoteAsset": "USDT",
                    "contractType": "PERPETUAL",
                    "status": "TRADING",
                    "filters": [{"filterType": "PRICE_FILTER", "tickSize": x.get("tickSz", "0")}],
                }
            )
        self._symbol_to_inst = symbol_to_inst
        self._inst_to_symbol = inst_to_symbol
        return {"symbols": out}

    def ticker_24h(self) -> dict[str, dict[str, Any]]:
        rows = self._get("/market/tickers", {"instType": "SWAP"})
        out: dict[str, dict[str, Any]] = {}
        for x in rows:
            inst = x.get("instId", "")
            symbol = self._inst_to_symbol.get(inst)
            if not symbol:
                continue
            try:
                last = float(x.get("last") or 0)
                open24 = float(x.get("open24h") or 0)
                vol_base = float(x.get("volCcy24h") or 0)
                quote_volume = vol_base * last
                change_pct = (last / open24 - 1.0) * 100.0 if open24 > 0 and last > 0 else 0.0
            except (TypeError, ValueError):
                continue
            out[symbol] = {
                "symbol": symbol,
                "lastPrice": str(last),
                "quoteVolume": str(quote_volume),
                "priceChangePercent": str(change_pct),
                "openPrice": str(open24),
            }
        return out

    def premium_index(self) -> dict[str, dict[str, Any]]:
        # Funding is fetched per-instrument on OKX. It is a small scoring
        # input, so the bulk scanner neutral-fills it instead of issuing
        # hundreds of extra requests; the report labels it unavailable.
        return {}

    def klines(self, symbol: str, interval: str, limit: int = 100, end_time: int | None = None) -> list[Candle]:
        inst = self._symbol_to_inst.get(symbol)
        if not inst:
            raise ExchangeError(f"Unknown OKX swap symbol: {symbol}")
        bar_map = {"4h": "4H", "1h": "1H", "15m": "15m", "5m": "5m"}
        params: dict[str, Any] = {"instId": inst, "bar": bar_map[interval], "limit": min(300, max(limit + 2, 2))}
        rows = self._get("/market/candles", params)
        step_ms = INTERVALS[interval] * 60_000
        out: list[Candle] = []
        for x in rows:
            try:
                if str(x[8]) != "1":
                    continue
                open_time = int(x[0])
                volume = float(x[6])
                quote_volume = float(x[7])
                o, h, l, c = map(float, x[1:5])
                out.append(
                    Candle(
                        open_time=open_time,
                        open=o,
                        high=h,
                        low=l,
                        close=c,
                        volume=volume,
                        close_time=open_time + step_ms - 1,
                        quote_volume=quote_volume,
                        trades=0,
                        taker_buy_base=volume * 0.5,
                        taker_buy_quote=quote_volume * 0.5,
                    )
                )
            except (ValueError, TypeError, IndexError):
                continue
        out.sort(key=lambda c: c.open_time)
        return out[-limit:]

    def open_interest(self, symbol: str) -> float | None:
        return None

    def open_interest_history(self, symbol: str, period: str = "5m", limit: int = 12) -> list[dict[str, Any]]:
        return []

    def long_short_ratio(self, symbol: str, period: str = "5m", limit: int = 6) -> list[dict[str, Any]]:
        return []


def get_perpetual_universe(info: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, float]]:
    """Return eligible USDT-M perpetual symbols and their price tick sizes."""
    symbols: dict[str, dict[str, Any]] = {}
    ticks: dict[str, float] = {}
    for item in info.get("symbols", []):
        if item.get("contractType") != "PERPETUAL" or item.get("quoteAsset") != "USDT" or item.get("status") != "TRADING":
            continue
        symbol = item["symbol"]
        symbols[symbol] = item
        tick = 0.0
        for f in item.get("filters", []):
            if f.get("filterType") == "PRICE_FILTER":
                try:
                    tick = float(f["tickSize"])
                except Exception:
                    tick = 0.0
        ticks[symbol] = tick
    return symbols, ticks


def drop_unclosed(candles: Iterable[Candle], now_ms: int) -> list[Candle]:
    return [c for c in candles if c.close_time < now_ms]


def fetch_symbol_frames(
    client: BinanceFutures,
    symbol: str,
    now_ms: int,
    limit: int = 100,
) -> dict[str, list[Candle]]:
    frames: dict[str, list[Candle]] = {}
    for tf in TIMEFRAMES:
        raw = client.klines(symbol, tf, limit=limit)
        closed = drop_unclosed(raw, now_ms)
        # Keep the newest `limit` closed bars that the endpoint supplied.
        frames[tf] = closed[-limit:]
    return frames


def fetch_all_frames(
    client: BinanceFutures,
    symbols: list[str],
    now_ms: int,
    limit: int = 100,
    workers: int = 6,
    progress: Any = None,
) -> tuple[dict[str, dict[str, list[Candle]]], dict[str, str]]:
    frames: dict[str, dict[str, list[Candle]]] = {}
    errors: dict[str, str] = {}

    def one(symbol: str) -> tuple[str, dict[str, list[Candle]]]:
        return symbol, fetch_symbol_frames(client, symbol, now_ms, limit=limit)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(one, s): s for s in symbols}
        for future in as_completed(futures):
            symbol = futures[future]
            try:
                _, data = future.result()
                frames[symbol] = data
            except Exception as exc:
                errors[symbol] = str(exc)
            if progress:
                progress(len(frames) + len(errors), len(symbols), symbol)
    return frames, errors


def utc_iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def cst_iso(ms: int) -> str:
    from datetime import timedelta

    return datetime.fromtimestamp(ms / 1000.0, timezone.utc).astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S UTC+8")
