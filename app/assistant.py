"""Secure AI assistant endpoints for the QUANTUM AI workspace.

The assistant explains verified application capabilities. It does not execute trades,
access broker credentials, or provide personalized investment recommendations.
"""
from collections import defaultdict, deque
import os
import time

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth import get_customer_for_session, init_auth_db
from app.subscriptions import payment_configured
from app.assistant_history import init_db as init_assistant_history_db, get_history as get_assistant_history, append_exchange as append_assistant_exchange, clear_history as clear_assistant_history

router = APIRouter(prefix="/api/assistant", tags=["AI assistant"])
SESSION_COOKIE = "quantum_session"
_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_RATE_LIMIT = 12
_RATE_WINDOW_SECONDS = 60

SYSTEM_PROMPT = """You are the QUANTUM AI in-app product assistant.
Help users understand the app, its screens, settings, account, subscriptions,
market-data sources, signals, broker connections, notifications, and troubleshooting.
Verified product facts: Home includes Forex and crypto watchlists and market charts.
Signals are Forex CALL / PUT / WAIT research analysis for eligible signed-in members;
the reference feed is spot-FX, not Pocket Option OTC, and orders are not sent to Pocket Option.
The crypto panel uses public CoinGecko data for its supported watchlist and is read-only.
IC Markets is supported through cTrader: demo account sync, demo manual orders with
stop-loss/take-profit, demo risk controls, and demo auto strategy code exist; customer
account connection and server engine configuration are required. Real-money cTrader
execution is disabled in this release. The Platforms page lists IC Markets/cTrader and
Pocket Option (signals-only); do not claim MEXC or other brokers are supported.
The account page provides customer sign-in, membership and USDT TRC20 checkout.
The listed monthly membership is USD 49 for 30 days; checkout requires the owner to
configure durable PostgreSQL storage and NOWPayments credentials. Registration is
closed unless the owner enables it. The Invite page grants 30 extra membership days
after 8 registered referrals and 2 paid referrals in the current reward cycle.
Telegram is informational and has /start, /help, /status, /forex, /markets, /price,
/signal and /backtest commands; it does not place orders. The Android floating signal
overlay shows signal information only and needs Android overlay permission.
Advertisements may be displayed by configured ad networks; never claim revenue or
ad delivery without a verified provider report.
Use only the verified product facts and capability status supplied below. If a detail
is not supplied, say you cannot verify it and direct the user to the app's Support
contact. Never claim an integration is connected or a trade/order was placed unless
the supplied status explicitly confirms it. You cannot execute trades, access accounts,
change settings, issue refunds, or see private customer records.
Clearly distinguish demo trading, paper trading, research signals, public market data,
and broker-confirmed executions. Pocket Option execution is not connected. Crypto
market data and crypto signals are read-only; crypto orders are not sent. cTrader
live-money execution is disabled in this release. Never imply guaranteed returns.
You are not a financial adviser and must not give personalized investment advice.
Be concise, friendly, practical, and explain the next safe step when useful.
"""

class AssistantChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[dict] = Field(default_factory=list, max_length=12)


def _provider_config() -> tuple[str, str, str]:
    provider = (os.getenv("QUANTUM_AI_PROVIDER") or os.getenv("AI_PROVIDER") or "groq").strip().lower()
    key = (os.getenv("QUANTUM_AI_API_KEY") or os.getenv("AI_API_KEY") or "").strip()
    defaults = {
        "groq": "llama-3.3-70b-versatile",
        "openai": "gpt-4.1-mini",
        "gemini": "gemini-2.5-flash",
    }
    model = (os.getenv("QUANTUM_AI_MODEL") or os.getenv("AI_MODEL") or defaults.get(provider, "")).strip()
    return provider, key, model


def _feature_status() -> dict:
    ctrader_configured = all(os.getenv(name, "").strip() for name in (
        "CTRADER_CLIENT_ID", "CTRADER_CLIENT_SECRET", "CTRADER_REDIRECT_URI"
    ))
    return {
        "home_dashboard": {
            "available": True,
            "details": "Forex and crypto market watchlists and charts are available in the dashboard when their public or connected feeds respond."
        },
        "signals": {
            "available": True,
            "access": "eligible signed-in members",
            "details": "Forex CALL / PUT / WAIT research analysis uses public spot-FX reference candles, not Pocket Option OTC prices. Pocket Option orders are not sent. Outcomes are customer-confirmed, not broker-verified."
        },
        "forex_market_data": {
            "available": True,
            "details": "Public spot-FX reference candles are used when available. They are not Pocket Option OTC prices."
        },
        "crypto_market_data": {
            "available": True,
            "details": "Public CoinGecko market data and crypto research charts are read-only. No crypto exchange orders are placed."
        },
        "platforms": {
            "supported": ["IC Markets through cTrader", "Pocket Option (signals-only)"],
            "details": "Only these two platform integrations are listed as supported in this release."
        },
        "ctrader": {
            "configured": ctrader_configured,
            "details": "IC Markets cTrader OAuth configuration is present." if ctrader_configured else "IC Markets cTrader OAuth credentials still need to be configured by the owner."
        },
        "ctrader_live_execution": {
            "enabled": False,
            "details": "Real-money cTrader execution is disabled in this release."
        },
        "ctrader_auto_engine": {
            "enabled": os.getenv("QUANTUM_CTRADER_AUTO_ENGINE_ENABLED", "").strip().lower() == "true",
            "details": "The server-side cTrader strategy engine is enabled." if os.getenv("QUANTUM_CTRADER_AUTO_ENGINE_ENABLED", "").strip().lower() == "true" else "The cTrader automation engine is currently disabled by server configuration."
        },
        "telegram": {
            "configured": bool((os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()),
            "details": "Informational commands only; Telegram does not place orders."
        },
        "account_and_membership": {
            "signup_enabled": os.getenv("ALLOW_CUSTOMER_SIGNUP", "").strip().lower() == "true",
            "monthly_price_usd": 49,
            "duration_days": 30,
            "payment_configured": payment_configured(),
        },
        "referrals": {
            "available": True,
            "registered_required": 8,
            "paid_required": 2,
            "reward_days": 30,
            "details": "A reward adds 30 membership days after 8 registered referrals and 2 paid referrals in the current reward cycle."
        },
        "android_floating_signal": {
            "available_in_android_app": True,
            "details": "Signal information overlay only; requires Android overlay permission and does not place broker orders."
        },
        "advertising": {
            "adsense_configured": bool(os.getenv("GOOGLE_ADSENSE_CLIENT_ID", "").strip() and os.getenv("GOOGLE_ADSENSE_BOTTOM_SLOT_ID", "").strip()),
            "details": "Ad placement is present in the dashboard; actual ad delivery depends on provider approval and fill."
        },
        "payments": {
            "configured": payment_configured()
        },
        "support": "supportveloxlabs@gmail.com",
    }


def _check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    from urllib.parse import urlsplit
    try:
        parsed = urlsplit(origin)
        if parsed.scheme not in {"http", "https"} or parsed.netloc.lower() != request.headers.get("host", "").lower():
            raise ValueError("origin mismatch")
    except ValueError:
        raise HTTPException(status_code=403, detail="Cross-origin request rejected")


def _allow_request(customer_id: str) -> None:
    now = time.monotonic()
    bucket = _RATE_BUCKETS[str(customer_id)]
    while bucket and now - bucket[0] > _RATE_WINDOW_SECONDS:
        bucket.popleft()
    if len(bucket) >= _RATE_LIMIT:
        raise HTTPException(status_code=429, detail="Assistant rate limit reached. Please wait a minute and try again.")
    bucket.append(now)


def _messages(payload: AssistantChatRequest, status: dict) -> list[dict]:
    messages = [{"role": "system", "content": SYSTEM_PROMPT + "\n\nVerified product status:\n" + str(status)}]
    for item in payload.history[-12:]:
        role = item.get("role")
        content = item.get("content")
        if role in {"user", "assistant"} and isinstance(content, str):
            clean = content.strip()[:1200]
            if clean:
                messages.append({"role": role, "content": clean})
    messages.append({"role": "user", "content": payload.message.strip()})
    return messages


async def _ask_openai_compatible(provider: str, key: str, model: str, messages: list[dict]) -> str:
    base = "https://api.groq.com/openai/v1/chat/completions" if provider == "groq" else "https://api.openai.com/v1/chat/completions"
    async with httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=8.0)) as client:
        response = await client.post(base, headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
            json={"model": model, "messages": messages, "temperature": 0.35, "max_tokens": 700})
        response.raise_for_status()
        data = response.json()
    answer = data["choices"][0]["message"]["content"]
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("AI provider returned an empty response")
    return answer.strip()


async def _ask_gemini(key: str, model: str, messages: list[dict]) -> str:
    system = messages[0]["content"]
    contents = []
    for item in messages[1:]:
        contents.append({"role": "model" if item["role"] == "assistant" else "user",
                         "parts": [{"text": item["content"]}]})
    async with httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=8.0)) as client:
        response = await client.post(
            "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent",
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            json={"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                  "generationConfig": {"temperature": 0.35, "maxOutputTokens": 700}},
        )
        response.raise_for_status()
        data = response.json()
    answer = data["candidates"][0]["content"]["parts"][0]["text"]
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("AI provider returned an empty response")
    return answer.strip()


@router.get("/status")
async def assistant_status():
    provider, key, model = _provider_config()
    return {
        "configured": bool(key and provider in {"groq", "openai", "gemini"}),
        "provider": provider if provider in {"groq", "openai", "gemini"} else "unsupported",
        "model": model if key else "",
        "features": _feature_status(),
    }


@router.post("/chat")
async def assistant_chat(payload: AssistantChatRequest, request: Request):
    _check_origin(request)
    init_auth_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Sign in to use the QUANTUM AI assistant.")
    _allow_request(str(customer["id"]))
    provider, key, model = _provider_config()
    if not key or provider not in {"groq", "openai", "gemini"} or not model:
        raise HTTPException(status_code=503, detail="The AI assistant is not configured yet. The owner must add an AI provider API key in the server environment.")
    init_assistant_history_db()
    saved_history = get_assistant_history(str(customer["id"]), limit=12)
    messages = _messages(AssistantChatRequest(message=payload.message, history=saved_history), _feature_status())
    try:
        if provider == "gemini":
            answer = await _ask_gemini(key, model, messages)
        else:
            answer = await _ask_openai_compatible(provider, key, model, messages)
    except httpx.HTTPStatusError as exc:
        logger_status = exc.response.status_code
        # Never return provider response bodies or credentials to the browser.
        raise HTTPException(status_code=502, detail=f"The AI provider returned an error (HTTP {logger_status}). Please try again shortly.")
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
        raise HTTPException(status_code=502, detail="The AI assistant could not get a valid response. Please try again shortly.")
    append_assistant_exchange(str(customer["id"]), payload.message.strip(), answer)
    return {"answer": answer, "provider": provider, "model": model, "history": get_assistant_history(str(customer["id"]), limit=40)}



@router.get("/history")
async def assistant_history(request: Request):
    _check_origin(request)
    init_auth_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Sign in to view your Quantum Core history.")
    init_assistant_history_db()
    return {"messages": get_assistant_history(str(customer["id"]), limit=40)}


@router.delete("/history")
async def delete_assistant_history(request: Request):
    _check_origin(request)
    init_auth_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Sign in to manage your Quantum Core history.")
    init_assistant_history_db()
    clear_assistant_history(str(customer["id"]))
    return {"cleared": True}
