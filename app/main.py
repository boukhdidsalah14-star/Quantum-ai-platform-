from contextlib import asynccontextmanager
import asyncio
from pathlib import Path
import hmac
import logging
import os
from urllib.parse import urlsplit
import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from app.crypto_market_data import ALLOWED_SYMBOLS, get_candles, get_market_overview
from app.market_universe import FOREX_PAIRS, BINARY_PAIRS, CRYPTO_ASSETS
from app.forex_market_data import get_candles as get_forex_candles, completed_candles as get_completed_forex_candles, get_market_overview as get_forex_market_overview
from app.otcharts_market_data import get_candles as get_pocket_candles, completed_candles as get_completed_pocket_candles
from app.otcharts_market_data import configured as otcharts_configured
from app.ctrader_oauth import (init_db as init_ctrader_oauth_db, configured as ctrader_oauth_configured, create_authorization as create_ctrader_authorization, complete_authorization as complete_ctrader_authorization, status as ctrader_authorization_status, delete_authorization as delete_ctrader_authorization, CTraderOAuthError)
from app.ctrader_risk import (init_db as init_ctrader_risk_db, update_settings as update_ctrader_risk_settings, set_emergency_stop as set_ctrader_emergency_stop, get_status as get_ctrader_risk_status, CTraderRiskBlocked)
from app.ctrader_permissions import (init_db as init_ctrader_permissions_db, get_permission as get_ctrader_permission, set_demo_permission as set_ctrader_demo_permission, set_live_permission as set_ctrader_live_permission, revoke_all_permissions as revoke_ctrader_permissions, CTraderPermissionError)
from app.ctrader_auto import (init_db as init_ctrader_auto_db, start_strategy as start_ctrader_auto_strategy, stop_strategy as stop_ctrader_auto_strategy, get_strategy as get_ctrader_auto_strategy, engine_loop as ctrader_auto_engine_loop)
from app.ctrader_open_api import (init_db as init_ctrader_sync_db, discover_demo_accounts as discover_ctrader_demo_accounts, sync_demo_account as sync_ctrader_demo_account, saved_snapshot as get_ctrader_snapshot, clear_snapshot as clear_ctrader_snapshot, discover_demo_symbols as discover_ctrader_demo_symbols, get_demo_candles as get_ctrader_demo_candles, open_demo_trade as open_ctrader_demo_trade, amend_demo_position as amend_ctrader_demo_position, close_demo_position as execute_ctrader_demo_close, get_demo_trade_history as get_ctrader_demo_history, discover_live_accounts as discover_ctrader_live_accounts, discover_live_symbols as discover_ctrader_live_symbols, sync_live_account as sync_ctrader_live_account, saved_live_snapshot as get_ctrader_live_snapshot, open_live_trade as open_ctrader_live_trade, amend_live_position as amend_ctrader_live_position, close_live_position as execute_ctrader_live_close, CTraderOpenAPIError)
from app.signals import analyze_candles
from app.signal_history import init_db as init_signal_history_db, record_signal, list_signals, set_signal_result, signal_statistics
from app.backtest import backtest_candles
from app.risk import evaluate_demo_risk
from app.brokers import broker_capabilities
from app.paper_trading import (init_paper_db, open_paper_trade, list_paper_trades, close_paper_trade)



from app.auth import (
    authenticate_customer, create_customer, create_session,
    get_customer_for_session, init_auth_db, revoke_session, signup_enabled,
    consume_login_attempt, clear_login_attempts,
)
from app.admin_auth import (
    OWNER_EMAIL, email_provider_ready, init_admin_auth_db,
    send_owner_login_code, verify_owner_login_code,
)
from app.subscriptions import (
    init_db as init_subscription_db, payment_configured, create_order as create_subscription_order,
    attach_payment, verify_ipn_signature, apply_finished_payment, subscription_for_customer,
    pending_order_for_customer, update_payment_status,
)
from app.referrals import init_db as init_referral_db, attach_signup as attach_referral_signup, dashboard as referral_dashboard, record_paid_order as record_referral_paid_order


load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
logger = logging.getLogger(__name__)
# HTTPX logs full request URLs; Telegram Bot API URLs contain the bot token.
# Suppress request-URL logging so secrets never appear in Render logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
SESSION_COOKIE = "quantum_session"

# Current release scope is intentionally paper/demo only. Keep real-money execution hard-disabled.
CTRADER_LIVE_EXECUTION_ENABLED = False
CTRADER_OAUTH_COOKIE = "quantum_ctrader_oauth_state"
TELEGRAM_TOKEN_ENV_NAMES = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_TOKEN", "BOT_TOKEN")


def _configured_telegram_token() -> tuple[str, str]:
    for name in TELEGRAM_TOKEN_ENV_NAMES:
        value = os.getenv(name, "").strip()
        if value:
            return value, name
    return "", ""


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    referral_code: str = Field(default="", max_length=32)


class AdminCodeRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    code: str = Field(default="", min_length=0, max_length=6)


class PaperTradeRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=20)
    side: str
    quantity: float = Field(gt=0, le=1000000)

class CTraderAccountSelection(BaseModel):
    account_id: str = Field(min_length=1, max_length=32)


class CTraderDemoOrderRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=32)
    side: str
    lots: float = Field(gt=0, le=0.01)
    stop_loss: float = Field(gt=0)
    take_profit: float = Field(gt=0)


class CTraderLiveOrderRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=32)
    side: str
    lots: float = Field(gt=0, le=0.01)
    stop_loss: float = Field(gt=0)
    take_profit: float = Field(gt=0)


class CTraderLiveAuthorizationRequest(BaseModel):
    enabled: bool
    acknowledge_risk: bool = False


class CTraderDemoProtectionRequest(BaseModel):
    position_id: str = Field(min_length=1, max_length=32)
    stop_loss: float = Field(gt=0)
    take_profit: float = Field(gt=0)


class CTraderDemoCloseRequest(BaseModel):
    position_id: str = Field(min_length=1, max_length=32)


class CTraderRiskSettingsRequest(BaseModel):
    max_daily_loss_pct: float = Field(ge=1, le=10)
    max_lots: float = Field(ge=0.001, le=0.01)
    max_open_positions: int = Field(ge=1, le=3)


class CTraderEmergencyStopRequest(BaseModel):
    enabled: bool

class CTraderDemoAuthorizationRequest(BaseModel):
    enabled: bool
    acknowledge_risk: bool = False


class CTraderAutoStartRequest(BaseModel):
    environment: str
    symbols: list[str] = Field(min_length=1, max_length=20)
    timeframe: str = Field(default="15m", min_length=2, max_length=3)
    lots: float = Field(default=0.001, gt=0, le=0.01)
    acknowledge_risk: bool = False


class CTraderAutoStopRequest(BaseModel):
    environment: str


def _check_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    try:
        parsed = urlsplit(origin)
        origin_host = parsed.netloc.lower()
        request_host = request.headers.get("host", "").lower()
        valid_scheme = parsed.scheme in {"http", "https"}
        if not valid_scheme or not origin_host or origin_host != request_host:
            raise ValueError("origin mismatch")
    except ValueError:
        raise HTTPException(status_code=403, detail="Cross-origin request rejected")


def _persistent_credentials_ready() -> bool:
    return (
        os.getenv("QUANTUM_PERSISTENT_STORAGE", "").strip().lower() == "true"
        and bool(os.getenv("QUANTUM_CREDENTIALS_ENCRYPTION_KEY", "").strip())
    )


def require_paid_customer(request: Request) -> dict:
    """Server-side gate for every premium signal and assistant operation."""
    init_auth_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Create an account or sign in to use the QUANTUM AI assistant.")
    access = subscription_for_customer(customer["id"])
    if not access.get("active"):
        raise HTTPException(status_code=402, detail="An active paid membership is required to generate signals. Subscribe to unlock the assistant.")
    return customer


def _session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE, token, max_age=30 * 24 * 60 * 60,
        httponly=True, secure=os.getenv("ENVIRONMENT", "development").lower() == "production",
        samesite="lax", path="/",
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_auth_db()
    init_subscription_db()
    init_signal_history_db()
    init_paper_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    init_ctrader_risk_db()
    init_ctrader_permissions_db()
    init_ctrader_auto_db()
    ctrader_auto_task = None
    if os.getenv("QUANTUM_CTRADER_AUTO_ENGINE_ENABLED", "").strip().lower() == "true":
        ctrader_auto_task = asyncio.create_task(ctrader_auto_engine_loop())
        app.state.ctrader_auto_engine_running = True
        logger.warning("FOREX_AUTO_ENGINE_STATE=RUNNING")
    else:
        app.state.ctrader_auto_engine_running = False
        logger.warning("FOREX_AUTO_ENGINE_STATE=DISABLED")
    bot = None
    token, token_env_name = _configured_telegram_token()
    if token:
        from app.telegram_bot import build_application
        bot = build_application(token)
        try:
            await bot.initialize()
            from app.telegram_bot import configure_telegram_menu
            telegram_identity = await bot.bot.get_me()
            logger.info("Telegram token authenticated from %s for bot @%s", token_env_name, telegram_identity.username)
            await configure_telegram_menu(bot)
            webhook_base = os.getenv("TELEGRAM_WEBAPP_URL", "").strip().rstrip("/")
            webhook_secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
            if not webhook_base.startswith("https://"):
                raise RuntimeError("TELEGRAM_WEBAPP_URL must be an HTTPS public URL")
            if len(webhook_secret) < 32:
                raise RuntimeError("TELEGRAM_WEBHOOK_SECRET must be configured with at least 32 characters")
            # Webhooks avoid competing getUpdates pollers and work reliably with one Render web service.
            await bot.start()
            await bot.bot.set_webhook(
                url=webhook_base + "/telegram/webhook",
                secret_token=webhook_secret,
                allowed_updates=["message"],
                drop_pending_updates=False,
            )
            app.state.telegram_bot = bot
            app.state.telegram_webhook_secret = webhook_secret
            logger.info("QUANTUM AI Telegram webhook registered successfully")
        except Exception:
            logger.exception("Telegram bot could not start; keeping the dashboard available")
            try:
                if bot.running:
                    await bot.stop()
                await bot.shutdown()
            except Exception:
                logger.exception("Telegram bot cleanup after startup failure was incomplete")
            bot = None
    else:
        logger.info("Telegram bot is not configured; dashboard will run without it")
    logger.info("OTCHARTS_POCKET_FEED_CONFIGURED=%s", otcharts_configured())
    try:
        yield
    finally:
        if ctrader_auto_task is not None:
            ctrader_auto_task.cancel()
            try:
                await ctrader_auto_task
            except asyncio.CancelledError:
                pass
        if bot is not None:
            if bot.running:
                await bot.stop()
            await bot.shutdown()


app = FastAPI(title="QUANTUM AI", version="0.5.0", description="Mobile trading workspace with customer identity foundation", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

class SignalResultRequest(BaseModel):
    result: str = Field(pattern="^(WIN|LOSS|DRAW)$")


class AdsDiagnosticEvent(BaseModel):
    event: str = Field(min_length=3, max_length=40)
    sdk_loaded: bool = False
    init_available: bool = False
    custom_element_defined: bool = False
    banner_has_content: bool = False
    adsense_configured: bool = False
    banner_height: float = Field(default=0, ge=0, le=1000)


@app.get("/api/ads/config")
async def public_ads_config():
    """Expose only public AdSense placement identifiers; never private ad-network credentials."""
    client_id = os.getenv("GOOGLE_ADSENSE_CLIENT_ID", "").strip()
    slot_id = os.getenv("GOOGLE_ADSENSE_BOTTOM_SLOT_ID", "").strip()
    valid_client = client_id.startswith("ca-pub-") and client_id[7:].isdigit()
    valid_slot = slot_id.isdigit()
    return {
        "enabled": bool(valid_client and valid_slot),
        "client_id": client_id if valid_client and valid_slot else "",
        "slot_id": slot_id if valid_client and valid_slot else "",
    }


@app.post("/api/ads/diagnostics")
async def ads_diagnostics(payload: AdsDiagnosticEvent):
    allowed_events = {
        "sdk_load_started", "sdk_load_failed", "sdk_loaded", "sdk_api_missing",
        "sdk_init_failed", "sdk_initialized", "banner_defined", "banner_rendered",
        "banner_empty", "adsense_configured", "adsense_disabled",
        "adsense_load_failed", "adsense_load_started", "frontend_error",
        "frontend_rejection",
    }
    if payload.event not in allowed_events:
        raise HTTPException(status_code=400, detail="Unsupported ad diagnostic event")
    logger.info(
        "ADS_DIAGNOSTIC event=%s sdk_loaded=%s init_available=%s "
        "custom_element_defined=%s banner_has_content=%s adsense_configured=%s banner_height=%.1f",
        payload.event, payload.sdk_loaded, payload.init_available,
        payload.custom_element_defined, payload.banner_has_content,
        payload.adsense_configured, payload.banner_height,
    )
    return {"ok": True}


@app.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    secret_header: str = Header(default="", alias="X-Telegram-Bot-Api-Secret-Token"),
):
    bot = getattr(request.app.state, "telegram_bot", None)
    expected = getattr(request.app.state, "telegram_webhook_secret", "")
    if bot is None or not expected or not hmac.compare_digest(secret_header, expected):
        raise HTTPException(status_code=403, detail="Invalid Telegram webhook")
    try:
        from telegram import Update
        payload = await request.json()
        update = Update.de_json(payload, bot.bot)
        await bot.process_update(update)
    except Exception:
        logger.exception("Telegram webhook update processing failed")
        raise HTTPException(status_code=400, detail="Telegram update could not be processed")
    return {"ok": True}


@app.get("/api/subscription")
async def get_subscription(request: Request):
    init_auth_db()
    init_subscription_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    return {
        **subscription_for_customer(customer["id"]),
        "price_usd": 49,
        "duration_days": 30,
        "payment_currency": "usdttrc20",
        "payment_configured": payment_configured(),
    }


@app.get("/api/subscription/order")
async def get_subscription_payment_order(request: Request):
    """Return only the signed-in customer's current pending checkout."""
    init_auth_db()
    init_subscription_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    return {"order": pending_order_for_customer(customer["id"])}


@app.post("/api/subscription/checkout")
async def create_subscription_checkout(request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_subscription_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    if subscription_for_customer(customer["id"]).get("active"):
        raise HTTPException(status_code=409, detail="Your membership is already active")
    if not payment_configured():
        raise HTTPException(status_code=503, detail="Payment setup is pending durable database and NOWPayments credentials")
    pending = pending_order_for_customer(customer["id"])
    if pending and pending.get("payment_id"):
        return pending
    api_key = os.getenv("NOWPAYMENTS_API_KEY", "").strip()
    public_url = os.getenv("QUANTUM_PUBLIC_URL", "").strip().rstrip("/")
    order_id = create_subscription_order(customer["id"])
    body = {
        "price_amount": "49.00",
        "price_currency": "usd",
        "pay_currency": "usdttrc20",
        "ipn_callback_url": public_url + "/api/payments/nowpayments/ipn",
        "order_id": order_id,
        "order_description": "QUANTUM AI monthly subscription - $49",
        "is_fixed_rate": False,
    }
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                "https://api.nowpayments.io/v1/payment",
                headers={"x-api-key": api_key, "Content-Type": "application/json"},
                json=body,
            )
            if response.is_error:
                # Safe diagnostic: provider response only; never log the API key.
                logger.warning("NOWPayments checkout rejected: HTTP %s; response=%s", response.status_code, response.text[:400])
                response.raise_for_status()
            payment = response.json()
        return attach_payment(order_id, payment)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        logger.warning("NOWPayments checkout creation failed: %s", str(exc)[:180])
        raise HTTPException(status_code=502, detail="NOWPayments could not create the checkout. No subscription was activated.")


@app.post("/api/subscription/refresh")
async def refresh_subscription_payment(request: Request):
    """Reconcile a pending customer payment directly with NOWPayments if its IPN is delayed."""
    _check_same_origin(request)
    init_auth_db()
    init_subscription_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not payment_configured():
        raise HTTPException(status_code=503, detail="Payment setup is not configured")
    pending = pending_order_for_customer(customer["id"])
    if not pending or not pending.get("payment_id"):
        return {"order": None, "subscription": subscription_for_customer(customer["id"])}
    api_key = os.getenv("NOWPAYMENTS_API_KEY", "").strip()
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(
                "https://api.nowpayments.io/v1/payment/" + str(pending["payment_id"]),
                headers={"x-api-key": api_key},
            )
            response.raise_for_status()
            payment = response.json()
        if (str(payment.get("payment_id") or "") != str(pending["payment_id"])
                or str(payment.get("order_id") or "") != str(pending["order_id"])):
            raise HTTPException(status_code=502, detail="Payment provider returned a mismatched payment record")
        status = str(payment.get("payment_status") or "").lower()
        if not status:
            raise HTTPException(status_code=502, detail="Payment provider returned no payment status")
        if status == "finished":
            result = apply_finished_payment(payment)
            record_referral_paid_order(pending["order_id"])
        else:
            update_payment_status(pending["order_id"], pending["payment_id"], status)
            result = {"accepted": True, "activated": False, "status": status}
        return {
            "order": pending_order_for_customer(customer["id"]),
            "payment": {"payment_status": status, "pay_currency": payment.get("pay_currency")},
            "result": result,
            "subscription": subscription_for_customer(customer["id"]),
        }
    except httpx.HTTPError as exc:
        logger.warning("NOWPayments status refresh failed: %s", str(exc)[:180])
        raise HTTPException(status_code=502, detail="Could not verify payment status with NOWPayments. Try again shortly.")


@app.post("/api/payments/nowpayments/ipn")
async def nowpayments_ipn(
    request: Request,
    signature: str = Header(default="", alias="x-nowpayments-sig"),
):
    init_subscription_db()
    secret = os.getenv("NOWPAYMENTS_IPN_SECRET", "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="Payment notifications are not configured")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid payment notification")
    if not isinstance(payload, dict) or not verify_ipn_signature(payload, signature, secret):
        raise HTTPException(status_code=401, detail="Invalid payment notification signature")
    try:
        result = apply_finished_payment(payload)
        if str(payload.get("payment_status") or "").lower() == "finished":
            record_referral_paid_order(payload.get("order_id"))
        return {"ok": True, **result}
    except ValueError as exc:
        logger.warning("NOWPayments notification rejected: %s", str(exc)[:180])
        raise HTTPException(status_code=400, detail="Payment notification did not match a valid subscription order")


@app.get("/api/brokers")
async def brokers():
    """Return verified implementation scope; this endpoint never claims a live account."""
    return broker_capabilities()


@app.get("/api/connections/ctrader/status")
async def ctrader_connection_status(request: Request):
    init_auth_db()
    init_ctrader_oauth_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    return {**ctrader_authorization_status(customer["id"]), "account_snapshot": get_ctrader_snapshot(customer["id"]), "live_account_snapshot": get_ctrader_live_snapshot(customer["id"])}


@app.post("/api/connections/ctrader/start")
async def start_ctrader_authorization(request: Request, response: Response):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        state, authorization_url = create_ctrader_authorization(customer["id"], "trading")
    except CTraderOAuthError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    response.set_cookie(
        CTRADER_OAUTH_COOKIE, state, max_age=600, httponly=True,
        secure=os.getenv("ENVIRONMENT", "development").lower() == "production",
        samesite="lax", path="/api/connections/ctrader",
    )
    return {"authorization_url": authorization_url, "expires_in": 600}


@app.get("/api/connections/ctrader/callback")
async def ctrader_authorization_callback(
    request: Request, code: str = "", state: str = "", error: str = ""
):
    cookie_state = request.cookies.get(CTRADER_OAUTH_COOKIE, "")
    try:
        if error:
            raise CTraderOAuthError("cTrader authorization was cancelled or declined")
        if not cookie_state or not state or not hmac.compare_digest(cookie_state, state):
            raise CTraderOAuthError("The secure connection session is invalid or expired. Please try again.")
        await complete_ctrader_authorization(code, cookie_state)
        destination = "/?ctrader=authorized"
    except CTraderOAuthError:
        logger.warning("cTrader OAuth callback could not be completed")
        destination = "/?ctrader=error"
    response = RedirectResponse(destination, status_code=303)
    response.delete_cookie(CTRADER_OAUTH_COOKIE, path="/api/connections/ctrader")
    return response


@app.get("/api/connections/ctrader/accounts")
async def ctrader_demo_accounts(request: Request):
    init_auth_db()
    init_ctrader_oauth_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not ctrader_authorization_status(customer["id"]).get("authorized"):
        raise HTTPException(status_code=409, detail="Authorize cTrader before discovering accounts")
    try:
        accounts = await discover_ctrader_demo_accounts(customer["id"])
        return {"accounts": accounts, "environment": "demo", "demo_execution_available": True, "customer_permission_required": True, "real_execution_enabled": False}
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/connections/ctrader/select")
async def select_ctrader_demo_account(payload: CTraderAccountSelection, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not ctrader_authorization_status(customer["id"]).get("authorized"):
        raise HTTPException(status_code=409, detail="Authorize cTrader before selecting an account")
    try:
        return await sync_ctrader_demo_account(customer["id"], payload.account_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/connections/ctrader/snapshot")
async def refresh_ctrader_demo_snapshot(request: Request):
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    snapshot = get_ctrader_snapshot(customer["id"])
    if not snapshot:
        raise HTTPException(status_code=404, detail="Select an IC Markets demo account first")
    try:
        return await sync_ctrader_demo_account(customer["id"], snapshot["account_id"])
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/connections/ctrader/markets")
async def ctrader_demo_markets(request: Request):
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        return {"markets": await discover_ctrader_demo_symbols(customer["id"]),
                "source": "IC Markets cTrader demo market data", "demo_execution_available": True, "customer_permission_required": True, "real_execution_enabled": False}
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/connections/ctrader/candles/{symbol}")
async def ctrader_demo_candles(
    symbol: str,
    request: Request,
    timeframe: str = Query(default="15m"),
    count: int = Query(default=80, ge=20, le=200),
):
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    snapshot = get_ctrader_snapshot(customer["id"])
    if not snapshot or snapshot.get("environment") != "demo":
        raise HTTPException(status_code=409, detail="Connect and sync your IC Markets demo account to use broker candles")
    try:
        return await get_ctrader_demo_candles(customer["id"], symbol, timeframe, count)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/connections/ctrader/demo/history")
async def ctrader_demo_trade_history(
    request: Request,
    days: int = Query(default=7, ge=1, le=30),
    limit: int = Query(default=100, ge=1, le=100),
):
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    snapshot = get_ctrader_snapshot(customer["id"])
    if not snapshot or snapshot.get("environment") != "demo":
        raise HTTPException(status_code=409, detail="Connect and sync your IC Markets demo account first")
    try:
        return await get_ctrader_demo_history(customer["id"], days, limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/connections/ctrader/demo/orders")
async def open_ctrader_demo_order(payload: CTraderDemoOrderRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not ctrader_authorization_status(customer["id"]).get("authorized"):
        raise HTTPException(status_code=409, detail="Authorize cTrader and select a demo account first")
    try:
        return await open_ctrader_demo_trade(
            customer["id"], payload.symbol, payload.side, payload.lots,
            payload.stop_loss, payload.take_profit,
        )
    except CTraderPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except CTraderRiskBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.patch("/api/connections/ctrader/demo/positions/protection")
async def amend_ctrader_demo_protection(payload: CTraderDemoProtectionRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        return await amend_ctrader_demo_position(
            customer["id"], payload.position_id, payload.stop_loss, payload.take_profit
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/connections/ctrader/demo/positions/close")
async def close_ctrader_demo_position(payload: CTraderDemoCloseRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        return await execute_ctrader_demo_close(customer["id"], payload.position_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))




@app.get("/api/connections/ctrader/live/accounts")
async def ctrader_live_accounts(request: Request):
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not ctrader_authorization_status(customer["id"]).get("authorized"):
        raise HTTPException(status_code=409, detail="Authorize cTrader before discovering live accounts")
    try:
        accounts = await discover_ctrader_live_accounts(customer["id"])
        return {"accounts": accounts, "environment": "live",
                "live_session_available": True, "live_execution_enabled":
                CTRADER_LIVE_EXECUTION_ENABLED}
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.get("/api/connections/ctrader/live/markets")
async def ctrader_live_markets(request: Request):
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        return {"markets": await discover_ctrader_live_symbols(customer["id"]),
                "source": "IC Markets cTrader live symbols",
                "environment": "live"}
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/connections/ctrader/live/select")
async def select_ctrader_live_account(payload: CTraderAccountSelection, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not ctrader_authorization_status(customer["id"]).get("authorized"):
        raise HTTPException(status_code=409, detail="Authorize cTrader before selecting a live account")
    try:
        return await sync_ctrader_live_account(customer["id"], payload.account_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.get("/api/connections/ctrader/live/snapshot")
async def refresh_ctrader_live_snapshot(request: Request):
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    snapshot = get_ctrader_live_snapshot(customer["id"])
    if not snapshot:
        raise HTTPException(status_code=404, detail="Select your IC Markets live account first")
    try:
        return await sync_ctrader_live_account(customer["id"], snapshot["account_id"])
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.get("/api/connections/ctrader/live/authorization")
async def get_ctrader_live_authorization(request: Request):
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    init_ctrader_permissions_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    snapshot = get_ctrader_live_snapshot(customer["id"])
    account_id = snapshot.get("account_id") if snapshot else None
    permission = get_ctrader_permission(customer["id"], account_id)
    return {**permission, "environment": "live",
            "customer_authorized": bool(ctrader_authorization_status(customer["id"]).get("authorized")),
            "account_selected": bool(account_id),
            "live_session_enabled": CTRADER_LIVE_EXECUTION_ENABLED,
            "live_execution_enabled": CTRADER_LIVE_EXECUTION_ENABLED}


@app.put("/api/connections/ctrader/live/authorization")
async def update_ctrader_live_authorization(payload: CTraderLiveAuthorizationRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    init_ctrader_permissions_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    snapshot = get_ctrader_live_snapshot(customer["id"])
    if not snapshot:
        raise HTTPException(status_code=409, detail="Connect and sync your own verified IC Markets live account first")
    if payload.enabled and os.getenv("QUANTUM_CTRADER_LIVE_TRADING_ENABLED", "").strip().lower() != "true":
        raise HTTPException(status_code=503, detail="Live execution is not enabled by the platform yet")
    try:
        permission = set_ctrader_live_permission(customer["id"], snapshot["account_id"],
                                                 payload.enabled, payload.acknowledge_risk)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {**permission, "environment": "live", "customer_authorized": True,
            "account_selected": True,
            "live_execution_enabled": CTRADER_LIVE_EXECUTION_ENABLED}



@app.get("/api/connections/ctrader/live/risk")
async def get_ctrader_live_risk(request: Request):
    init_auth_db()
    init_ctrader_sync_db()
    init_ctrader_risk_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    snapshot = get_ctrader_live_snapshot(customer["id"])
    return get_ctrader_risk_status(customer["id"], snapshot.get("account_id") if snapshot else None)


@app.put("/api/connections/ctrader/live/risk")
async def update_ctrader_live_risk(payload: CTraderRiskSettingsRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_risk_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        update_ctrader_risk_settings(customer["id"], payload.max_daily_loss_pct,
                                     payload.max_lots, payload.max_open_positions)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    snapshot = get_ctrader_live_snapshot(customer["id"])
    return get_ctrader_risk_status(customer["id"], snapshot.get("account_id") if snapshot else None)


@app.post("/api/connections/ctrader/live/risk/emergency-stop")
async def set_ctrader_live_emergency_stop(payload: CTraderEmergencyStopRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_risk_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    set_ctrader_emergency_stop(customer["id"], payload.enabled)
    snapshot = get_ctrader_live_snapshot(customer["id"])
    return get_ctrader_risk_status(customer["id"], snapshot.get("account_id") if snapshot else None)


@app.post("/api/connections/ctrader/live/orders")
async def open_ctrader_live_order(payload: CTraderLiveOrderRequest, request: Request):
    raise HTTPException(status_code=503, detail="Live Forex execution is not enabled in this release")
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not ctrader_authorization_status(customer["id"]).get("authorized"):
        raise HTTPException(status_code=409, detail="Authorize cTrader and select your live account first")
    try:
        return await open_ctrader_live_trade(
            customer["id"], payload.symbol, payload.side, payload.lots,
            payload.stop_loss, payload.take_profit)
    except CTraderPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except CTraderRiskBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.patch("/api/connections/ctrader/live/positions/protection")
async def amend_ctrader_live_protection(payload: CTraderDemoProtectionRequest, request: Request):
    raise HTTPException(status_code=503, detail="Live Forex execution is not enabled in this release")
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        return await amend_ctrader_live_position(
            customer["id"], payload.position_id, payload.stop_loss, payload.take_profit)
    except CTraderPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/connections/ctrader/live/positions/close")
async def close_ctrader_live_position(payload: CTraderDemoCloseRequest, request: Request):
    raise HTTPException(status_code=503, detail="Live Forex execution is not enabled in this release")
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        return await execute_ctrader_live_close(customer["id"], payload.position_id)
    except CTraderPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.get("/api/connections/ctrader/demo/authorization")
async def get_ctrader_demo_authorization(request: Request):
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    init_ctrader_permissions_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    snapshot = get_ctrader_snapshot(customer["id"])
    account_id = snapshot.get("account_id") if snapshot and snapshot.get("environment") == "demo" else None
    return {**get_ctrader_permission(customer["id"], account_id),
            "customer_authorized": bool(ctrader_authorization_status(customer["id"]).get("authorized")),
            "account_selected": bool(account_id), "live_trading_available": False}


@app.put("/api/connections/ctrader/demo/authorization")
async def update_ctrader_demo_authorization(payload: CTraderDemoAuthorizationRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    init_ctrader_permissions_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    snapshot = get_ctrader_snapshot(customer["id"])
    if not snapshot or snapshot.get("environment") != "demo":
        raise HTTPException(status_code=409, detail="Connect and sync your own IC Markets demo account first")
    try:
        permission = set_ctrader_demo_permission(customer["id"], snapshot["account_id"],
                                                 payload.enabled, payload.acknowledge_risk)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {**permission, "customer_authorized": True, "account_selected": True,
            "live_trading_available": False}


@app.get("/api/connections/ctrader/demo/risk")
async def get_ctrader_demo_risk(request: Request):
    init_auth_db()
    init_ctrader_risk_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    snapshot = get_ctrader_snapshot(customer["id"])
    return get_ctrader_risk_status(customer["id"], snapshot.get("account_id") if snapshot else None)


@app.put("/api/connections/ctrader/demo/risk")
async def update_ctrader_demo_risk(payload: CTraderRiskSettingsRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_risk_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        update_ctrader_risk_settings(customer["id"], payload.max_daily_loss_pct,
                                     payload.max_lots, payload.max_open_positions)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    snapshot = get_ctrader_snapshot(customer["id"])
    return get_ctrader_risk_status(customer["id"], snapshot.get("account_id") if snapshot else None)


@app.post("/api/connections/ctrader/demo/risk/emergency-stop")
async def set_ctrader_demo_emergency_stop(payload: CTraderEmergencyStopRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_risk_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    set_ctrader_emergency_stop(customer["id"], payload.enabled)
    snapshot = get_ctrader_snapshot(customer["id"])
    return get_ctrader_risk_status(customer["id"], snapshot.get("account_id") if snapshot else None)


@app.delete("/api/connections/ctrader")
async def disconnect_ctrader_account(request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    clear_ctrader_snapshot(customer["id"])
    revoke_ctrader_permissions(customer["id"])
    return {"deleted": delete_ctrader_authorization(customer["id"])}


@app.get("/api/auth/config")
async def auth_config():
    """Expose non-sensitive account availability to the dashboard."""
    return {"registration_enabled": signup_enabled(), "admin_email": OWNER_EMAIL,
            "admin_login_enabled": email_provider_ready()}


@app.post("/api/auth/admin/request-code")
async def request_admin_login_code(payload: AdminCodeRequest, request: Request):
    _check_same_origin(request)
    if payload.email.strip().lower() != OWNER_EMAIL:
        raise HTTPException(status_code=404, detail="Passwordless administrator login is unavailable")
    try:
        send_owner_login_code(payload.email)
    except ValueError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {"sent": True, "message": "A one-time login code was sent to your administrator email."}


@app.post("/api/auth/admin/verify-code")
async def verify_admin_login_code(payload: AdminCodeRequest, request: Request, response: Response):
    _check_same_origin(request)
    init_auth_db()
    init_admin_auth_db()
    customer = verify_owner_login_code(payload.email, payload.code)
    if not customer:
        raise HTTPException(status_code=401, detail="The code is invalid or expired. Request a new code.")
    token = create_session(customer["id"])
    _session_cookie(response, token)
    return {"customer": customer, "authenticated": True, "admin": True, "lifetime_premium": True}


@app.get("/health")
async def health(request: Request):
    bot = getattr(request.app.state, "telegram_bot", None)
    return {
        "status": "ok",
        "service": "quantum-ai",
        "market_data": "public-read-only",
        "telegram_configured": bool(_configured_telegram_token()[0]),
        "telegram_bot_running": bool(bot and bot.running),
        "telegram_webhook_active": bool(bot and getattr(request.app.state, "telegram_webhook_secret", "")),
        "webapp_url_configured": os.getenv("TELEGRAM_WEBAPP_URL", "").strip().startswith("https://"),
        "customer_auth": "available",
        "ctrader_auto_engine_enabled": os.getenv("QUANTUM_CTRADER_AUTO_ENGINE_ENABLED", "").strip().lower() == "true",
        "ctrader_auto_engine_running": bool(getattr(request.app.state, "ctrader_auto_engine_running", False)),
        "credential_storage_ready": _persistent_credentials_ready(),
        "ctrader_oauth_configured": ctrader_oauth_configured(),
        "ctrader_account_execution_enabled": False,
        "ctrader_demo_execution_available": True,
        "ctrader_live_execution_enabled": False,
        "order_execution": False,
        "trading_enabled": False,
    }


@app.post("/api/auth/register")
async def register(payload: Credentials, request: Request, response: Response):
    _check_same_origin(request)
    if payload.email.strip().lower() == OWNER_EMAIL:
        raise HTTPException(status_code=403, detail="The administrator account must use its one-time email code")
    if not signup_enabled():
        raise HTTPException(status_code=403, detail="Customer registration is not open yet")
    init_auth_db()
    try:
        customer = create_customer(payload.email, payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    init_referral_db()
    attach_referral_signup(customer["id"], payload.referral_code)
    token = create_session(customer["id"])
    _session_cookie(response, token)
    return {"customer": customer, "authenticated": True}


@app.get("/api/referrals")
async def get_referral_dashboard(request: Request):
    init_auth_db()
    init_subscription_db()
    init_referral_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    return referral_dashboard(customer["id"], str(request.base_url).rstrip("/"))


@app.post("/api/auth/login")
async def login(payload: Credentials, request: Request, response: Response):
    _check_same_origin(request)
    init_auth_db()
    client_ip = request.client.host if request.client else "unknown"
    if not consume_login_attempt(payload.email, client_ip):
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again in 15 minutes.")
    customer = authenticate_customer(payload.email, payload.password)
    if not customer:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    clear_login_attempts(payload.email, client_ip)
    token = create_session(customer["id"])
    _session_cookie(response, token)
    return {"customer": customer, "authenticated": True}


@app.get("/api/auth/me")
async def auth_me(request: Request):
    init_auth_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    return {"customer": customer, "authenticated": True}


@app.post("/api/auth/logout")
async def logout(request: Request, response: Response):
    _check_same_origin(request)
    revoke_session(request.cookies.get(SESSION_COOKIE))
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax",
                           secure=os.getenv("ENVIRONMENT", "development").lower() == "production")
    return {"authenticated": False}


@app.get("/api/paper/trades")
async def paper_trades(request: Request):
    init_auth_db()
    init_paper_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    trades = list_paper_trades(customer["id"])
    try:
        quotes = {item["symbol"]: float(item["price"]) for item in await get_market_overview()}
    except httpx.HTTPError:
        quotes = {}
    for trade in trades:
        mark = quotes.get(trade["symbol"])
        if trade["status"] == "open" and mark is not None:
            sign = 1 if trade["side"] == "long" else -1
            trade["mark_price"] = mark
            trade["unrealized_pnl"] = (mark - trade["entry_price"]) * trade["quantity"] * sign
    return {"mode": "paper", "trades": trades, "execution": "simulated_only"}


@app.post("/api/paper/trades")
async def create_paper_trade(payload: PaperTradeRequest, request: Request, idempotency_key: str = Header(default="", alias="Idempotency-Key")):
    _check_same_origin(request)
    init_auth_db()
    init_paper_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        markets_data = await get_market_overview()
        quote = next((item for item in markets_data if item["symbol"] == payload.symbol.upper()), None)
        if not quote:
            raise HTTPException(status_code=503, detail="No current public quote for this paper-trading market")
        trade = open_paper_trade(customer["id"], payload.symbol, payload.side, payload.quantity,
                                 float(quote["price"]), None, None, idempotency_key)
        return {"trade": trade, "mode": "paper", "execution": "simulated_only"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="Public quote unavailable; paper order was not created")


@app.post("/api/paper/trades/{trade_id}/close")
async def close_paper_trade_endpoint(trade_id: str, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_paper_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    trades = list_paper_trades(customer["id"])
    owned = next((trade for trade in trades if trade["id"] == trade_id and trade["status"] == "open"), None)
    if not owned:
        raise HTTPException(status_code=404, detail="Open paper trade not found")
    try:
        markets_data = await get_market_overview()
        quote = next((item for item in markets_data if item["symbol"] == owned["symbol"]), None)
        if not quote:
            raise HTTPException(status_code=503, detail="No current public quote; paper trade remains open")
        trade = close_paper_trade(customer["id"], trade_id, float(quote["price"]))
        return {"trade": trade, "mode": "paper", "execution": "simulated_only"}
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="Public quote unavailable; paper trade remains open")


@app.get("/api/market-universe")
async def market_universe():
    """Return the agreed analysis watchlists; stablecoin assets are excluded."""
    return {
        "forex": FOREX_PAIRS,
        "binary_options": BINARY_PAIRS,
        "crypto": CRYPTO_ASSETS,
        "crypto_quote_currency": "USDT",
        "crypto_source": "CoinGecko public market data",
        "execution_enabled": False,
    }


@app.get("/api/markets")
async def markets():
    try:
        return {"source": "CoinGecko public crypto market data", "markets": await get_market_overview()}
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="Public market data is temporarily unavailable")


@app.get("/api/candles/{symbol}")
async def candles(symbol: str, interval: str = Query(default="1h"), limit: int = Query(default=72, ge=20, le=200)):
    try:
        return {"symbol": symbol.upper(), "interval": interval, "source": "CoinGecko public market data", "candles": await get_candles(symbol, interval, limit)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="Public candle data is temporarily unavailable")


@app.get("/api/signals/crypto/{symbol}")
async def crypto_signal(
    symbol: str,
    request: Request,
    timeframe: str = Query(default="1h"),
):
    """Calculate a premium read-only indicator signal from public crypto candles."""
    customer = require_paid_customer(request)
    if timeframe not in {"1h", "4h", "1d"}:
        raise HTTPException(status_code=400, detail="Crypto signal timeframe must be 1h, 4h, or 1d")
    if symbol.upper() not in ALLOWED_SYMBOLS:
        raise HTTPException(status_code=400, detail="Unsupported crypto market")
    try:
        candle_data = await get_candles(symbol, timeframe, 100)
        result = analyze_candles(candle_data, timeframe)
        result.update({"symbol": symbol.upper(), "category": "crypto",
                       "trade_bias": "LONG" if result["direction"] == "CALL" else "SHORT" if result["direction"] == "PUT" else "WAIT",
                       "source": "CoinGecko public market candles",
                       "execution_enabled": False})
        if customer:
            result["history_id"] = record_signal(customer["id"], "crypto", symbol.upper(), timeframe,
                result["direction"], result.get("signal_strength", "low"), result.get("score", 0),
                result.get("last_close"), result.get("source", "CoinGecko"))
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Crypto historical data is temporarily unavailable")


@app.get("/api/backtest/crypto/{symbol}")
async def crypto_backtest(
    symbol: str,
    request: Request,
    timeframe: str = Query(default="1h"),
    lookahead_candles: int = Query(default=1, ge=1, le=4),
):
    """Evaluate historical crypto signal direction for paid members only."""
    require_paid_customer(request)
    if timeframe not in {"1h", "4h", "1d"}:
        raise HTTPException(status_code=400, detail="Crypto backtest timeframe must be 1h, 4h, or 1d")
    if symbol.upper() not in ALLOWED_SYMBOLS:
        raise HTTPException(status_code=400, detail="Unsupported crypto market")
    try:
        candle_data = await get_candles(symbol, timeframe, 200)
        result = backtest_candles(candle_data, timeframe, lookahead_candles)
        result.update({"symbol": symbol.upper(), "category": "crypto",
                       "source": "CoinGecko public historical candles",
                       "execution_enabled": False})
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Crypto historical data is temporarily unavailable")


@app.get("/api/risk/policy")
async def risk_policy():
    """Return the fixed demo-only risk policy; no order execution is enabled."""
    return evaluate_demo_risk(0.0, 0, 0)


@app.get("/api/market-data/forex/markets")
async def forex_markets():
    try:
        markets = await get_forex_market_overview()
        return {"source": "Yahoo Finance public Forex data", "category": "forex",
                "account_connected": False, "execution_enabled": False, "markets": markets}
    except (ValueError, httpx.HTTPError):
        raise HTTPException(status_code=502, detail="Yahoo Finance Forex market data is temporarily unavailable")


@app.get("/api/market-data/forex/candles/{symbol}")
async def forex_candles(symbol: str, granularity: int = Query(default=900),
                        count: int = Query(default=100, ge=20, le=200)):
    try:
        return {"symbol": symbol, "granularity": granularity,
                "source": "Yahoo Finance public Forex data",
                "candles": await get_forex_candles(symbol, granularity, count),
                "execution_enabled": False}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Yahoo Finance Forex candles are temporarily unavailable")


@app.get("/api/market-data/forex/diagnostic")
async def forex_feed_diagnostic():
    """Safe one-shot provider diagnostic; never returns or logs the OTCharts credential."""
    api_key = os.getenv("OTCHARTS_API_KEY", "").strip()
    if not api_key:
        return {"ok": False, "key_configured": False, "stage": "configuration",
                "message": "OTCHARTS_API_KEY is missing on the service"}
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=5.0)) as client:
        try:
            venues_response = await client.get("https://otcharts.com/v1/venues", headers=headers)
            venues_status = venues_response.status_code
            if venues_response.is_error:
                return {"ok": False, "key_configured": True, "stage": "venues",
                        "provider_http_status": venues_status,
                        "message": "OTCharts rejected the key or venue-access lookup"}
            venues = venues_response.json().get("venues", [])
            pocket_option_access = next((bool(v.get("open")) for v in venues if v.get("id") == "otc"), False)
            if not pocket_option_access:
                return {"ok": False, "key_configured": True, "stage": "book_access",
                        "provider_http_status": venues_status, "pocket_option_access": False,
                        "message": "This OTCharts key does not currently have the Pocket Option book enabled"}
            candles_response = await client.get(
                "https://otcharts.com/v1/candles",
                params={"venue": "otc", "symbol": "EURUSD_otc", "tf": 60, "limit": 2},
                headers=headers,
            )
            if candles_response.is_error:
                return {"ok": False, "key_configured": True, "stage": "candles",
                        "pocket_option_access": True, "provider_http_status": candles_response.status_code,
                        "message": "Pocket Option book is enabled but its EURUSD_otc candle request was refused"}
            rows = candles_response.json().get("candles", [])
            valid = isinstance(rows, list) and len(rows) >= 2 and all(
                isinstance(row, dict) and all(k in row for k in ("time", "open", "high", "low", "close"))
                for row in rows
            )
            return {"ok": bool(valid), "key_configured": True, "stage": "complete" if valid else "schema",
                    "pocket_option_access": True, "provider_http_status": candles_response.status_code,
                    "candle_count": len(rows) if isinstance(rows, list) else 0,
                    "message": "Pocket Option candles are reachable" if valid else "Provider response did not contain valid candle rows"}
        except (httpx.HTTPError, ValueError, TypeError):
            logger.exception("OTCharts safe diagnostic failed")
            return {"ok": False, "key_configured": True, "stage": "network_or_json",
                    "message": "OTCharts diagnostic request failed; check Render logs for sanitized exception"}


@app.get("/api/signals/forex/{symbol}")
async def forex_signal(symbol: str, request: Request, timeframe: str = Query(default="15m")):
    customer = require_paid_customer(request)
    intervals = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800,
                 "1h": 3600, "4h": 14400, "1d": 86400}
    if timeframe not in intervals:
        raise HTTPException(status_code=400, detail="Unsupported signal timeframe")
    if symbol not in {item["symbol"] for item in BINARY_PAIRS}:
        raise HTTPException(status_code=400, detail="Unsupported binary-options signal market")
    try:
        # Prefer venue-specific Pocket Option candles when configured. Preserve the previously
        # working public-feed path as a graceful fallback so the assistant doesn't
        # dead-end with "no candles" solely because OTCharts is absent.
        if otcharts_configured():
            try:
                raw_candles = await get_pocket_candles(symbol, intervals[timeframe], 100)
                candles = get_completed_pocket_candles(raw_candles)
                source = "OTCharts Pocket Option venue candles"
            except httpx.HTTPError as pocket_feed_error:
                # A configured key can still be expired, rate-limited, or lack
                # Pocket Option OTC venue access. Fall back to real public spot-FX candles rather
                # than returning a dead-end error; label the proxy transparently.
                logger.warning(
                    "Pocket Option OTC candle provider unavailable (%s); using public spot-FX proxy",
                    type(pocket_feed_error).__name__,
                )
                raw_candles = await get_forex_candles(symbol, intervals[timeframe], 100)
                candles = get_completed_forex_candles(raw_candles)
                source = "Yahoo Finance spot-FX proxy (not Pocket Option OTC feed)"
        else:
            raw_candles = await get_forex_candles(symbol, intervals[timeframe], 100)
            candles = get_completed_forex_candles(raw_candles)
            source = "Yahoo Finance spot-FX proxy (not Pocket Option OTC feed)"
        result = analyze_candles(candles, timeframe)
        result.update({"symbol": symbol, "category": "forex", "market_type": "binary_options",
                       "source": source, "execution_enabled": False})
        if customer:
            result["history_id"] = record_signal(customer["id"], "forex", symbol, timeframe,
                result["direction"], result.get("signal_strength", "low"), result.get("score", 0),
                result.get("last_close"), result["source"])
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Pocket Option candle feed is temporarily unavailable; no signal was generated")

@app.get("/api/signals/history")
async def customer_signal_history(request: Request, limit: int = Query(default=50, ge=1, le=100)):
    init_auth_db()
    init_signal_history_db()
    customer = require_paid_customer(request)
    return {"signals": list_signals(customer["id"], limit), "statistics": signal_statistics(customer["id"]),
            "result_method": "customer_confirmed", "note": "Win/loss/draw outcomes are manually confirmed by you; they are not verified by a broker."}


@app.post("/api/signals/history/{signal_id}/result")
async def update_customer_signal_result(signal_id: str, payload: SignalResultRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_signal_history_db()
    customer = require_paid_customer(request)
    try:
        updated = set_signal_result(customer["id"], signal_id, payload.result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not updated:
        raise HTTPException(status_code=404, detail="Signal not found or already settled")
    return {"signal": updated, "statistics": signal_statistics(customer["id"]),
            "result_method": "customer_confirmed"}


@app.head("/", include_in_schema=False)
async def dashboard_head():
    # Render and uptime monitors commonly probe the root with HEAD.
    # Return a clean 200 without downloading the dashboard HTML.
    return Response(status_code=200)



@app.get("/download-apk")
async def download_latest_apk():
    """Send the browser directly to the published Android APK file."""
    return RedirectResponse(
        "https://github.com/boukhdidsalah14-star/Quantum-ai-platform-/releases/download/android-qa-latest/app-debug.apk",
        status_code=302,
    )

@app.get("/manifest.webmanifest")
async def pwa_manifest():
    return FileResponse(ROOT / "static" / "quantum-pwa.webmanifest", media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})

@app.get("/service-worker.js")
async def pwa_service_worker():
    return FileResponse(ROOT / "static" / "service-worker.js", media_type="application/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

@app.get("/download")
async def download_landing_page():
    return FileResponse(
        ROOT / "static" / "download.html",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache"},
    )

@app.get("/")
async def dashboard():
    return FileResponse(
        ROOT / "static" / "index.html",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache"},
    )



@app.get("/api/connections/ctrader/auto")
async def get_ctrader_auto_status(request: Request):
    init_auth_db()
    init_ctrader_sync_db()
    init_ctrader_auto_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    demo = get_ctrader_snapshot(customer["id"])
    live = get_ctrader_live_snapshot(customer["id"])
    return {
        "engine_enabled": os.getenv("QUANTUM_CTRADER_AUTO_ENGINE_ENABLED", "").strip().lower() == "true",
        "engine_mode": "inline",
        "demo_strategy": get_ctrader_auto_strategy(customer["id"], demo["account_id"], "demo") if demo and demo.get("account_id") else None,
        "live_strategy": get_ctrader_auto_strategy(customer["id"], live["account_id"], "live") if live and live.get("account_id") else None,
        "demo_account_connected": bool(demo),
        "demo_trading_authorized": bool(
            get_ctrader_permission(customer["id"], demo["account_id"])["demo_trading_authorized"]
        ) if demo and demo.get("account_id") else False,
        "live_account_connected": bool(live),
    }


@app.post("/api/connections/ctrader/auto/start")
async def start_ctrader_auto(request_data: CTraderAutoStartRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_oauth_db()
    init_ctrader_sync_db()
    init_ctrader_permissions_db()
    init_ctrader_auto_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not request_data.acknowledge_risk:
        raise HTTPException(status_code=400, detail="Confirm the automated-trading risk acknowledgement first")
    if not ctrader_authorization_status(customer["id"]).get("authorized"):
        raise HTTPException(status_code=409, detail="Connect and authorize your cTrader account first")
    env = str(request_data.environment or "").lower()
    if env != "demo":
        raise HTTPException(status_code=400, detail="Only cTrader demo automation is available in this release")
    snapshot = get_ctrader_snapshot(customer["id"])
    if not snapshot or snapshot.get("environment") != env:
        raise HTTPException(status_code=409, detail=f"Connect and sync your IC Markets {env} account first")
    try:
        available_symbols = await discover_ctrader_demo_symbols(customer["id"])
        broker_symbols = {
            str(item["symbol"]).replace("/", "").upper(): item
            for item in available_symbols
        }
        requested = [str(symbol).replace("/", "").upper() for symbol in request_data.symbols]
        if any(symbol not in broker_symbols for symbol in requested):
            raise ValueError("Select only enabled symbols listed by your IC Markets cTrader account")
        unsupported = [
            symbol for symbol in requested
            if broker_symbols[symbol].get("asset_class") not in {"forex", "crypto"}
        ]
        if unsupported:
            raise ValueError("The AutoTrader currently supports broker-listed Forex and crypto symbols only")
        strategy = start_ctrader_auto_strategy(
            customer["id"], snapshot["account_id"], env, request_data.symbols,
            request_data.timeframe, request_data.lots)
        return {"ok": True, "strategy": strategy, "engine_enabled":
                os.getenv("QUANTUM_CTRADER_AUTO_ENGINE_ENABLED", "").strip().lower() == "true"}
    except CTraderPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except CTraderOpenAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/connections/ctrader/auto/stop")
async def stop_ctrader_auto(request_data: CTraderAutoStopRequest, request: Request):
    _check_same_origin(request)
    init_auth_db()
    init_ctrader_sync_db()
    init_ctrader_auto_db()
    customer = get_customer_for_session(request.cookies.get(SESSION_COOKIE))
    if not customer:
        raise HTTPException(status_code=401, detail="Authentication required")
    env = str(request_data.environment or "").lower()
    snapshot = get_ctrader_snapshot(customer["id"]) if env == "demo" else get_ctrader_live_snapshot(customer["id"])
    if not snapshot or not snapshot.get("account_id"):
        raise HTTPException(status_code=409, detail=f"No selected {env} account")
    return {"ok": True, "strategy": stop_ctrader_auto_strategy(
        customer["id"], snapshot["account_id"], env)}