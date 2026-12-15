"""Public Yahoo Finance candle adapter for Forex analysis only.

This module supplies read-only market data. It does not connect to or place orders
with any broker.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

# Reuse completed provider responses across dashboard, assistant and signal calls.
# A bounded stale-while-refresh cache makes repeat signal requests responsive
# without inventing candles or altering the signal thresholds.
_RAW_CACHE: dict[tuple[str, str, str], tuple[float, list[dict[str, Any]]]] = {}
_RAW_LOCKS: dict[tuple[str, str, str], asyncio.Lock] = {}
_CACHE_TTL = {"1m": 12, "5m": 25, "15m": 45, "30m": 60, "1h": 120, "1d": 300}


def _cache_key(symbol: str, interval: str, range_: str) -> tuple[str, str, str]:
    return symbol, interval, range_


async def _refresh_cached(key: tuple[str, str, str]) -> list[dict[str, Any]]:
    lock = _RAW_LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        cached = _RAW_CACHE.get(key)
        ttl = _CACHE_TTL.get(key[1], 30)
        if cached and time.monotonic() - cached[0] < ttl:
            return cached[1]
        fresh = await _fetch_uncached(key[0], key[1], key[2])
        _RAW_CACHE[key] = (time.monotonic(), fresh)
        return fresh


async def _cached_fetch(symbol: str, interval: str, range_: str) -> list[dict[str, Any]]:
    key = _cache_key(symbol, interval, range_)
    cached = _RAW_CACHE.get(key)
    ttl = _CACHE_TTL.get(interval, 30)
    if cached:
        age = time.monotonic() - cached[0]
        if age < ttl:
            return [dict(row) for row in cached[1]]
        # If stale but still within a bounded window, serve the last real
        # provider candles immediately and refresh in the background.
        # Serve a bounded real cached snapshot while refreshing in background,
        # rather than blocking every signal request on provider latency.
        if age < min(max(ttl * 20, ttl * 5), 600):
            lock = _RAW_LOCKS.setdefault(key, asyncio.Lock())
            if not lock.locked():
                asyncio.create_task(_refresh_cached(key))
            return [dict(row) for row in cached[1]]
    fresh = await _refresh_cached(key)
    return [dict(row) for row in fresh]

SYMBOLS = {
    "frxEURUSD": "EURUSD=X",
    "frxGBPUSD": "GBPUSD=X",
    "frxUSDJPY": "USDJPY=X",
    "frxAUDUSD": "AUDUSD=X",
    "frxUSDCAD": "USDCAD=X",
    "frxUSDCHF": "USDCHF=X",
    "frxNZDUSD": "NZDUSD=X",
    "frxEURJPY": "EURJPY=X",
    "frxGBPJPY": "GBPJPY=X",
    "frxEURGBP": "EURGBP=X",
    "frxEURAUD": "EURAUD=X",
    "frxEURNZD": "EURNZD=X",
    "frxEURCAD": "EURCAD=X",
    "frxEURCHF": "EURCHF=X",
    "frxGBPAUD": "GBPAUD=X",
    "frxGBPCAD": "GBPCAD=X",
    "frxGBPCHF": "GBPCHF=X",
    "frxGBPNZD": "GBPNZD=X",
    "frxAUDJPY": "AUDJPY=X",
    "frxCADJPY": "CADJPY=X",
    "frxCHFJPY": "CHFJPY=X",
    "frxNZDJPY": "NZDJPY=X",
    "frxAUDCAD": "AUDCAD=X",
    "frxAUDCHF": "AUDCHF=X",
    "frxAUDNZD": "AUDNZD=X",
    "frxCADCHF": "CADCHF=X",
    "frxNZDCAD": "NZDCAD=X",
    "frxNZDCHF": "NZDCHF=X",
    "frxXAUUSD": "XAUUSD=X",
    "frxUSDJPY": "JPY=X",
    "frxUSDCAD": "CAD=X",
    "frxUSDCHF": "CHF=X",
}
LABELS = {
    "frxEURUSD": "EUR/USD",
    "frxGBPUSD": "GBP/USD",
    "frxUSDJPY": "USD/JPY",
    "frxAUDUSD": "AUD/USD",
    "frxUSDCAD": "USD/CAD",
    "frxUSDCHF": "USD/CHF",
    "frxNZDUSD": "NZD/USD",
    "frxEURJPY": "EUR/JPY",
    "frxGBPJPY": "GBP/JPY",
    "frxEURGBP": "EUR/GBP",
    "frxEURAUD": "EUR/AUD",
    "frxEURNZD": "EUR/NZD",
    "frxEURCAD": "EUR/CAD",
    "frxEURCHF": "EUR/CHF",
    "frxGBPAUD": "GBP/AUD",
    "frxGBPCAD": "GBP/CAD",
    "frxGBPCHF": "GBP/CHF",
    "frxGBPNZD": "GBP/NZD",
    "frxAUDJPY": "AUD/JPY",
    "frxCADJPY": "CAD/JPY",
    "frxCHFJPY": "CHF/JPY",
    "frxNZDJPY": "NZD/JPY",
    "frxAUDCAD": "AUD/CAD",
    "frxAUDCHF": "AUD/CHF",
    "frxAUDNZD": "AUD/NZD",
    "frxCADCHF": "CAD/CHF",
    "frxNZDCAD": "NZD/CAD",
    "frxNZDCHF": "NZD/CHF",
    "frxXAUUSD": "XAU/USD",
}
GRANULARITY = {60: "1m", 300: "5m", 900: "15m", 1800: "30m", 3600: "1h", 14400: "1h", 86400: "1d"}
RANGES = {"1m": "5d", "5m": "1mo", "15m": "1mo", "30m": "1mo", "1h": "3mo", "1d": "1y"}


async def _fetch_uncached(symbol: str, interval: str, range_: str) -> list[dict[str, Any]]:
    ticker = SYMBOLS.get(symbol)
    if not ticker:
        raise ValueError("Unsupported Forex symbol")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(10.0, connect=5.0),
        headers={"User-Agent": "Mozilla/5.0 QUANTUM-AI/1.0"},
    ) as client:
        response = await client.get(url, params={"interval": interval, "range": range_})
        response.raise_for_status()
        payload = response.json()
    chart = payload.get("chart", {})
    if chart.get("error"):
        raise httpx.HTTPError(str(chart["error"]))
    results = chart.get("result") or []
    if not results:
        raise httpx.HTTPError(f"No public candles returned for {symbol}")
    result = results[0]
    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    candles = []
    for i, stamp in enumerate(timestamps):
        values = {key: (quote.get(key) or [None] * len(timestamps))[i] for key in ("open", "high", "low", "close", "volume")}
        if any(values[k] is None for k in ("open", "high", "low", "close")):
            continue
        candles.append({
            "time": int(stamp) * 1000,
            "open": float(values["open"]),
            "high": float(values["high"]),
            "low": float(values["low"]),
            "close": float(values["close"]),
            "volume": float(values["volume"] or 0),
        })
    return candles


def completed_candles(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Exclude the newest potentially-forming candle before generating signals."""
    if not isinstance(candles, list) or len(candles) < 2:
        return []
    return candles[:-1]


async def get_candles(symbol: str, granularity: int = 900, count: int = 100) -> list[dict[str, Any]]:
    if granularity not in GRANULARITY:
        raise ValueError("Unsupported Forex candle interval")
    interval = GRANULARITY[granularity]
    candles = await _cached_fetch(symbol, interval, RANGES[interval])
    if granularity == 14400:
        grouped: dict[int, list[dict[str, Any]]] = {}
        for candle in candles:
            bucket = (candle["time"] // 1000 // 14400) * 14400
            grouped.setdefault(bucket, []).append(candle)
        candles = [{
            "time": bucket * 1000,
            "open": rows[0]["open"],
            "high": max(row["high"] for row in rows),
            "low": min(row["low"] for row in rows),
            "close": rows[-1]["close"],
            "volume": sum(row["volume"] for row in rows),
        } for bucket, rows in sorted(grouped.items())]
    return candles[-max(20, min(int(count), 200)):]


async def warm_default_signal_cache() -> None:
    """Best-effort warmup for the app's default 15-minute signal timeframe."""
    semaphore = asyncio.Semaphore(4)

    async def warm(symbol: str) -> None:
        async with semaphore:
            try:
                await get_candles(symbol, 900, 100)
            except (ValueError, httpx.HTTPError):
                pass

    await asyncio.gather(*(warm(symbol) for symbol in SYMBOLS))


async def get_market_overview() -> list[dict[str, Any]]:
    async def one(symbol: str) -> dict[str, Any]:
        try:
            candles = await get_candles(symbol, 900, 2)
            last = candles[-1] if candles else {}
            return {
                "symbol": symbol,
                "display_name": LABELS[symbol],
                "price": last.get("close"),
                "is_suspended": not bool(last),
            }
        except (ValueError, httpx.HTTPError):
            return {
                "symbol": symbol,
                "display_name": LABELS[symbol],
                "price": None,
                "is_suspended": True,
            }
    return await asyncio.gather(*(one(symbol) for symbol in SYMBOLS))
