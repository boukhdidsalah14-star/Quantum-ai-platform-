"""Read-only OTCharts Pocket Option candle adapter for QUANTUM AI."""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any

import httpx

BASE_URL = "https://otcharts.com/v1/candles"
VENUE = "otc"
SYMBOLS = {
    "frxEURUSD": "EURUSD_otc",
    "frxGBPUSD": "GBPUSD_otc",
    "frxUSDJPY": "USDJPY_otc",
    "frxAUDUSD": "AUDUSD_otc",
    "frxUSDCAD": "USDCAD_otc",
    "frxUSDCHF": "USDCHF_otc",
    "frxNZDUSD": "NZDUSD_otc",
    "frxEURJPY": "EURJPY_otc",
    "frxGBPJPY": "GBPJPY_otc",
    "frxXAUUSD": "XAUUSD_otc",
}
TIMEFRAMES = {60: 60, 300: 300, 900: 900, 1800: 1800,
               3600: 3600, 14400: 14400, 86400: 86400}
_CACHE: dict[tuple[str, int], tuple[float, list[dict[str, Any]]]] = {}
_LOCKS: dict[tuple[str, int], asyncio.Lock] = {}
_CACHE_TTL_SECONDS = 90


def configured() -> bool:
    return bool(os.getenv("OTCHARTS_API_KEY", "").strip())


async def _fetch(symbol: str, tf: int) -> list[dict[str, Any]]:
    key = os.getenv("OTCHARTS_API_KEY", "").strip()
    if not key:
        raise httpx.HTTPStatusError(
            "OTCHARTS_API_KEY is not configured",
            request=httpx.Request("GET", BASE_URL),
            response=httpx.Response(503, request=httpx.Request("GET", BASE_URL)),
        )
    ot_symbol = SYMBOLS.get(symbol)
    if not ot_symbol:
        raise ValueError("Unsupported Pocket Option Forex symbol")
    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=5.0)) as client:
        response = await client.get(
            BASE_URL,
            params={"venue": VENUE, "symbol": ot_symbol, "tf": tf, "limit": 200},
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
        )
        response.raise_for_status()
        payload = response.json()
    rows = payload.get("candles")
    if not isinstance(rows, list) or not rows:
        raise httpx.HTTPError(f"OTCharts returned no candles for {ot_symbol}")
    normalized = []
    for row in rows:
        try:
            stamp = int(row["time"])
            o, h, low, close = (float(row[k]) for k in ("open", "high", "low", "close"))
            volume = float(row.get("volume") or 0)
        except (KeyError, TypeError, ValueError) as exc:
            raise httpx.HTTPError("OTCharts candle response had an invalid schema") from exc
        normalized.append({"time": stamp * 1000, "open": o, "high": h,
                          "low": low, "close": close, "volume": volume})
    normalized.sort(key=lambda candle: candle["time"])
    return normalized


async def get_candles(symbol: str, granularity: int = 900, count: int = 100) -> list[dict[str, Any]]:
    if granularity not in TIMEFRAMES:
        raise ValueError("Unsupported OTCharts Pocket Option timeframe")
    key = (symbol, granularity)
    cached = _CACHE.get(key)
    if cached and time.monotonic() - cached[0] < _CACHE_TTL_SECONDS:
        return [dict(row) for row in cached[1][-max(20, min(int(count), 200)):]]
    lock = _LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        cached = _CACHE.get(key)
        if cached and time.monotonic() - cached[0] < _CACHE_TTL_SECONDS:
            return [dict(row) for row in cached[1][-max(20, min(int(count), 200)):]]
        fresh = await _fetch(symbol, granularity)
        _CACHE[key] = (time.monotonic(), fresh)
        return [dict(row) for row in fresh[-max(20, min(int(count), 200)):]]


def completed_candles(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(candles, list) or len(candles) < 2:
        return []
    return candles[:-1]


async def get_market_overview() -> list[dict[str, Any]]:
    # This overview is deliberately lazy: one request per symbol can spend quota.
    # UI signal/candle requests populate the cache; overview reports cached values only.
    result = []
    for symbol, label in [
        ("frxEURUSD", "EUR/USD"), ("frxGBPUSD", "GBP/USD"),
        ("frxUSDJPY", "USD/JPY"), ("frxAUDUSD", "AUD/USD"),
        ("frxUSDCAD", "USD/CAD"), ("frxUSDCHF", "USD/CHF"),
        ("frxNZDUSD", "NZD/USD"), ("frxEURJPY", "EUR/JPY"),
        ("frxGBPJPY", "GBP/JPY"), ("frxXAUUSD", "XAU/USD"),
    ]:
        cached = _CACHE.get((symbol, 900))
        last = cached[1][-1] if cached and cached[1] else {}
        result.append({"symbol": symbol, "display_name": label,
                      "price": last.get("close"), "is_suspended": not bool(last),
                      "data_source": "OTCharts Pocket Option"})
    return result
