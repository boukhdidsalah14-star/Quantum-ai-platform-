# QUANTUM AI assistant setup

The QUANTUM CORE assistant is a server-side AI feature. Its API key is never sent to
the browser or packaged into the Android application.

## Configure the provider

In the Render service's **Environment** settings, add:

| Variable | Required | Example |
| --- | --- | --- |
| `QUANTUM_AI_PROVIDER` | No | `groq` |
| `QUANTUM_AI_API_KEY` | Yes | Your provider API key |
| `QUANTUM_AI_MODEL` | No | `llama-3.3-70b-versatile` |

Supported providers:

- **Groq** (default): `QUANTUM_AI_PROVIDER=groq`, default model `llama-3.3-70b-versatile`.
- **Gemini**: `QUANTUM_AI_PROVIDER=gemini`, default model `gemini-2.5-flash`.
- **OpenAI**: `QUANTUM_AI_PROVIDER=openai`, default model `gpt-4.1-mini`.

The shorter aliases `AI_PROVIDER`, `AI_API_KEY`, and `AI_MODEL` are also accepted.
Use the `QUANTUM_AI_*` names for new deployments.

Create an API key directly with the selected provider. API usage/billing is separate
from a ChatGPT subscription. Review the provider's current pricing, usage limits,
data handling and terms before choosing a production account. Never commit a real
key to Git or put it in browser/mobile code.

After adding or changing variables, redeploy/restart the Render service. Check
`GET /api/assistant/status`; it returns the provider and model name, whether a key
is configured, and non-secret feature configuration status. It never returns the key.

## Access and behavior

- Chat requests require a signed-in QUANTUM AI customer session.
- The endpoint applies a per-customer in-process rate limit (12 requests/minute).
- The browser keeps the current conversation history in memory only; it is not
  persisted to the server or synced across devices.
- Optional speech input and spoken AI replies use browser speech APIs when supported.
- The assistant explains product features and verified server configuration. It
  cannot place trades, change settings, access private broker records, or guarantee
  market outcomes.
- Pocket Option order execution is not connected. Crypto market data is read-only.
  cTrader real-money execution remains disabled in this release.

## API

- `GET /api/assistant/status` — public, non-secret provider and feature status.
- `POST /api/assistant/chat` — authenticated chat request:

```json
{
  "message": "How do I connect my cTrader demo account?",
  "history": []
}
```

A successful response includes `answer`, `provider`, and `model`.
