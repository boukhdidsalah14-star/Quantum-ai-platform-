# QUANTUM AI buyer handover

This document describes the current software scope and the work a buyer must complete
to take independent ownership. It is not a claim that every external integration or
production operation has been activated.

## Included product

- Mobile-first web/PWA trading workspace and Android WebView wrapper.
- Forex and crypto market watchlists and charts.
- Forex CALL / PUT / WAIT research signals and customer-confirmed signal history.
- IC Markets through cTrader: OAuth connection flow, demo account sync, demo manual
  orders with risk checks, demo position controls, and a configurable demo strategy
  engine.
- Pocket Option signals-only interface. Pocket Option account execution is not connected.
- Public CoinGecko crypto market data and research charts; crypto order execution is
  not connected.
- Customer sign-in, membership, USDT TRC20 payment integration, and referral rewards.
- Telegram informational bot and Android floating signal-information overlay.
- QUANTUM CORE AI product assistant with Groq, Gemini, or OpenAI provider support.

## Verified release limitations

- cTrader real-money execution is hard-disabled in the current release.
- cTrader demo automation requires customer OAuth, account selection/authorization,
  risk acknowledgement, and the server-side engine setting.
- Pocket Option order execution is not connected.
- Crypto data/signals are read-only and do not send exchange orders.
- Signal outcomes are manually customer-confirmed, not independently broker-verified.
- AI assistant responses require an owner-provided provider API key.
- AI chat is available to signed-in customers; conversation history is currently kept
  in browser memory and is not synchronized or persisted.
- Registration is closed unless ALLOW_CUSTOMER_SIGNUP=true.
- Payment activation requires durable PostgreSQL storage, NOWPayments API credentials,
  an IPN secret, and a correct public HTTPS URL.
- Ad placement in the interface does not guarantee provider approval, fill, or revenue.
- Android overlay behavior and signed release packaging still require physical-device
  and release-key verification.

## New owner setup

1. Transfer the GitHub repository and confirm the buyer controls its organization,
   billing, branch protections, and deployment credentials.
2. Transfer or recreate the Render service under the buyer's Render account.
3. Configure a buyer-owned persistent PostgreSQL database and verify backup/restore.
4. Configure required secrets in Render's private environment settings, including the
   buyer-owned QUANTUM_ADMIN_EMAIL, RESEND_API_KEY, QUANTUM_EMAIL_FROM and
   QUANTUM_ADMIN_OTP_SECRET values. Do not commit secrets to the repository or include
   them in an APK.
5. Create a buyer-owned AI provider account and set QUANTUM_AI_PROVIDER,
   QUANTUM_AI_API_KEY, and optionally QUANTUM_AI_MODEL. See
   AI_ASSISTANT_SETUP.md.
6. Configure buyer-owned cTrader/Spotware application credentials and verify OAuth
   callback URLs. Start with demo accounts.
7. Configure buyer-owned NOWPayments credentials and verify signed IPN callbacks
   using test payments before accepting customer money.
8. Replace support contacts, public URLs, branding assets, privacy/terms content,
   and customer-facing policies with buyer-approved information.
9. Review all platform terms, payment restrictions, consumer-protection requirements,
   and applicable financial-services rules before advertising signals or trading tools.
10. Build and test the Android release using buyer-controlled signing credentials.
    Verify the WebView, overlay permission, session handling, and navigation on
    supported physical Android devices.

## Deployment and environment

The repository includes render.yaml, Dockerfile, .env.example, CI workflows,
and local run instructions in the main README. Keep the production registration
setting closed until the buyer has completed database, authentication, payment,
monitoring, and support verification.

Never transfer a personal provider key as a substitute for creating buyer-owned
credentials. Rotate all credentials during handover and revoke the seller's access
after the transfer is accepted.

## Acceptance evidence

Before representing the product as production-ready, retain:

- Successful CI run for the exact release commit.
- Live health and assistant-status checks.
- Successful AI chat test using the buyer's own key.
- Authentication, subscription, payment webhook and referral tests.
- cTrader demo lifecycle and emergency-stop tests.
- Backup/restore evidence and operational monitoring.
- Android release build and physical-device test report.
- Final legal, privacy, advertising and platform-terms review.