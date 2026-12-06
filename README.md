# Living Hermes (`living-hermes`)

Always-on proactivity and configurable autonomy plugin for **Hermes Agent v0.22+**.

## Architecture ("Compile-Once, Decide-Fast, Act-Deep")
1. **Layer 0 — Zero-LLM Universal Ingestion:** Dynamically detects added/removed MCPs & tools in Hermes (`CapabilityWatcher`), compiles read-only declarative probes once (`ProbeCompiler`), polls deltas with 0 LLM tokens (`ProbeRunner`), and merges them with omnichannel conversation hooks into a unified `SignalBus` and `OpenLoopManager` backed by Hermes's native memory (including Holographic).
2. **Layer 1 — System 1 Decision Layer (Jev):** Uses `ContextPacker` (strict `<= 1500` char budget) to send compact, high-signal context to **Jev (`typesafe-sdk`)** for fast calibrated `Choice`/`Score`/`Noul` triage and per-category autonomy policy gating (with resilient fallback).
3. **Layer 2 — System 2 Investigator & Omnichannel Delivery:** Wakes Hermes's full tools only when Jev approves, synthesizes Dots-style findings with explicit uncertainty and self-follow-ups, executes authorized actions with immutable audit logging, and delivers/learns across all connected Hermes Gateway channels.

## VPS Installation & Validation

```bash
# 1. Install into Hermes Agent (v0.22+)
hermes plugins install /path/to/living-hermes
hermes plugins enable living-hermes

# 2. Validate catalog compliance & health
hermes plugins validate /path/to/living-hermes --install-deps
hermes plugins doctor

# 3. Configure Jev (optional; falls back gracefully if unset)
export TYPESAFE_API_KEY="your-typesafe-api-key"

# 4. One-step setup (starts safely in Shadow Mode)
hermes living setup
hermes living shadow

# 5. Go live when ready
hermes living mode live
```

## Local Testing

```bash
python -m pytest -v
```
