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
DEFAULT_LIMITS = {"4h": 150, "1h": 200, "15m": 250, "5m": 300}


def normalize_timeframe_limits(limit: int | dict[str, int] | None = None) -> dict[str, int]:
    """Return a positive closed-candle limit for every analysis timeframe."""
    if limit is None:
        return dict(DEFAULT_LIMITS)
    if isinstance(limit, int):
        value = max(55, int(limit))
        return {tf: value for tf in TIMEFRAMES}
    out: dict[str, int] = {}
    for tf in TIMEFRAMES:
        value = int(limit.get(tf, DEFAULT_LIMITS[tf]))
        if value < 55:
            raise ValueError(f"{tf} K线数量至少需要55根，收到{value}")
        out[tf] = value
    return out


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
        # Binance includes the in-progress candle when endTime is omitted.
        # Fetch one extra so drop_unclosed() can still return the requested
        # number of truly closed bars.
        request_limit = min(1500, limit + 1)
        params: dict[str, Any] = {"symbol": symbol, "interval": interval, "limit": request_limit}
        if end_time is not None:
            params["endTime"] = end_time
        # For limit <= 100 the public endpoint's weight is 1.
        weight = 1 if request_limit <= 100 else 2 if request_limit <= 500 else 5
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

    def derivatives_snapshot(self, symbol: str) -> dict[str, Any]:
        """Actual OI history plus taker-flow proxy from closed Binance K-lines."""
        rows = self.open_interest_history(symbol, period="5m", limit=12)
        oi_usd: list[float] = []
        oi_contracts: list[float] = []
        for item in rows:
            try:
                oi_usd.append(float(item.get("sumOpenInterestValue") or 0.0))
                oi_contracts.append(float(item.get("sumOpenInterest") or 0.0))
            except (TypeError, ValueError):
                continue
        if not oi_usd or not all(x > 0 for x in oi_usd):
            return {"source": "Binance /futures/data/openInterestHist", "open_interest_usd": None, "oi_change_pct": None}
        return {
            "source": "Binance /futures/data/openInterestHist (per-instrument)，CVD代理来自K线takerBuyQuote",
            "open_interest_usd": oi_usd[-1],
            "open_interest_contracts": oi_contracts[-1],
            "oi_change_pct": (oi_usd[-1] / oi_usd[0] - 1.0) * 100.0 if oi_usd[0] > 0 else None,
            "oi_window": f"{len(oi_usd)}×5m",
            "funding_rate": None,
            "taker_buy_ratio": None,
            "cvd_proxy": None,
        }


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
        step_ms = INTERVALS[interval] * 60_000
        out: dict[int, Candle] = {}
        after: str | None = None
        # OKX /market/candles caps a page at 300 rows and may include the
        # in-progress candle. To really obtain 300 CLOSED 5M bars (or any
        # requested count), paginate backward with `after` until fulfilled.
        for _ in range(4):
            need = limit - len(out)
            if need <= 0:
                break
            page_limit = min(300, max(need + 2, 2))
            params: dict[str, Any] = {"instId": inst, "bar": bar_map[interval], "limit": page_limit}
            if after is not None:
                params["after"] = after
            rows = self._get("/market/candles", params)
            if not rows:
                break
            before = len(out)
            oldest = after
            for x in rows:
                try:
                    open_time = int(x[0])
                    oldest = str(open_time) if oldest is None else str(min(int(oldest), open_time))
                    if str(x[8]) != "1":
                        continue
                    volume = float(x[6])
                    quote_volume = float(x[7])
                    o, h, l, c = map(float, x[1:5])
                    out[open_time] = Candle(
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
                except (ValueError, TypeError, IndexError):
                    continue
            if len(out) == before or oldest is None:
                break
            after = oldest
        out_list = sorted(out.values(), key=lambda c: c.open_time)
        return out_list[-limit:]

    def open_interest(self, symbol: str) -> float | None:
        return None

    def open_interest_history(self, symbol: str, period: str = "5m", limit: int = 12) -> list[dict[str, Any]]:
        return []

    def long_short_ratio(self, symbol: str, period: str = "5m", limit: int = 6) -> list[dict[str, Any]]:
        return []

    def derivatives_snapshot(self, symbol: str) -> dict[str, Any]:
        """OKX public per-instrument OI history + funding + aggregate taker flow.

        Taker buy/sell volumes from OKX rubik are aggregated for all contracts
        of the base currency rather than for a single instId; the report labels
        this as a market-wide coin flow proxy. No liquidation heat-map data is
        available from these public endpoints.
        """
        inst = self._symbol_to_inst.get(symbol)
        if not inst:
            return {}
        ccy = inst.split("-", 1)[0].upper()
        out: dict[str, Any] = {
            "source": "OKX /public/funding-rate + /rubik/stat/contracts/open-interest-history + /rubik/stat/taker-volume",
            "funding_rate": None,
            "open_interest_usd": None,
            "open_interest_contracts": None,
            "oi_change_pct": None,
            "oi_window": "12×5m",
            "taker_buy_ratio": None,
            "cvd_proxy": None,
        }
        try:
            rows = self._get("/public/funding-rate", {"instId": inst})
            if rows:
                out["funding_rate"] = float(rows[0].get("fundingRate") or 0.0)
        except Exception:
            pass
        try:
            raw = self._get("/rubik/stat/contracts/open-interest-history", {"instId": inst, "period": "5m"})
            rows = sorted(raw, key=lambda x: int(x[0]))[-12:]
            oi_usd = [float(x[3]) for x in rows if len(x) >= 4 and float(x[3]) > 0]
            oi_contracts = [float(x[1]) for x in rows if len(x) >= 2 and float(x[1]) > 0]
            if oi_usd:
                out["open_interest_usd"] = oi_usd[-1]
                out["open_interest_contracts"] = oi_contracts[-1] if oi_contracts else None
                out["oi_change_pct"] = (oi_usd[-1] / oi_usd[0] - 1.0) * 100.0 if oi_usd[0] > 0 else None
                out["oi_window"] = f"{len(oi_usd)}×5m"
        except Exception:
            pass
        try:
            raw = self._get("/rubik/stat/taker-volume", {"ccy": ccy, "instType": "CONTRACTS", "period": "5m"})
            rows = sorted(raw, key=lambda x: int(x[0]))[-12:]
            # OKX documents this response row as [ts, sellVol, buyVol].
            # Reading x[1] as "buy" reverses the sign of CVD/active flow.
            buys = [float(x[2]) for x in rows if len(x) >= 3 and float(x[2]) >= 0]
            sells = [float(x[1]) for x in rows if len(x) >= 3 and float(x[1]) >= 0]
            total = sum(buys) + sum(sells)
            if total > 0:
                out["taker_buy_ratio"] = sum(buys) / total
                out["cvd_proxy"] = (sum(buys) - sum(sells)) / total
                out["flow_window"] = f"{len(rows)}×5m, OKX全合约按币聚合"
        except Exception:
            pass
        return out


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
    limit: int | dict[str, int] | None = None,
) -> dict[str, list[Candle]]:
    frames: dict[str, list[Candle]] = {}
    limits = normalize_timeframe_limits(limit)
    for tf in TIMEFRAMES:
        requested = limits[tf]
        raw = client.klines(symbol, tf, limit=requested)
        closed = drop_unclosed(raw, now_ms)
        # Keep up to the newest per-timeframe count of truly closed bars.
        frames[tf] = closed[-requested:]
    return frames


def fetch_all_frames(
    client: BinanceFutures,
    symbols: list[str],
    now_ms: int,
    limit: int | dict[str, int] | None = None,
    workers: int = 6,
    progress: Any = None,
) -> tuple[dict[str, dict[str, list[Candle]]], dict[str, str]]:
    frames: dict[str, dict[str, list[Candle]]] = {}
    errors: dict[str, str] = {}
    limits = normalize_timeframe_limits(limit)

    def one(symbol: str) -> tuple[str, dict[str, list[Candle]]]:
        return symbol, fetch_symbol_frames(client, symbol, now_ms, limit=limits)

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
