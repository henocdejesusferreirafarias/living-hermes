# Living Hermes (`living-hermes`) — Design Specification

**Date:** 2026-12-06  
**Status:** Draft for User Review  
**Target Platform:** Hermes Agent v0.22+ (Plugin Catalog Compliant)

---

## 1. Overview & Goals

**Living Hermes** (`living-hermes`) is an always-on proactivity and configurable autonomy plugin for **Hermes Agent**. It transforms Hermes from a reactive assistant into an active, context-aware partner that notices unresolved threads across all user channels and external sources, investigates them deeply before speaking, acts autonomously within user-approved risk boundaries, and schedules its own follow-ups.

### Problems Solved (vs. Existing Approaches)
1. **Complex, brittle setup:** Replaces manual source-by-source connector setup with **LLM-compiled deterministic probes** that automatically discover and adapt to whatever MCP servers, tools, and CLIs exist in the user's Hermes environment — including sources added or removed *after* initial setup.
2. **High 24/7 inference cost:** Continuous polling executes in pure Python (0 LLM tokens). Fast, cheap, calibrated decisions run on **Jev (TypeSafe AI System One)** via `typesafe-sdk`. The heavy Hermes reasoning model (**System 2**) wakes up *only* when Jev approves a high-signal opportunity.
3. **Siloed context & channels:** Unifies signals from **all** external sources (emails, calendars, repos, feeds, custom MCPs) and **all** Hermes messaging channels (Telegram, WhatsApp, Discord, Slack, Signal, Matrix, CLI, Desktop). Open Loops ("fios soltos") can originate from *any* signal, cross-reference Hermes's native memory provider (including Holographic or default memory), and learn from interactions on any channel.
4. **Insufficient or unsafe autonomy:** Uses Jev's calibrated probabilities (`Choice`, `Score`, `Noul`) as a **Risk & Confidence Policy Gate** allowing configurable maximum autonomy per action category, with full audit logging and Shadow Mode onboarding.

---

## 2. Hermes Plugin Compliance & Repository Layout

Designed from day one to pass `hermes plugins validate --install-deps` and qualify for future submission to the official **Hermes Plugin Catalog** (`NousResearch/hermes-agent/plugin-catalog/living-hermes.yaml`).

```text
living-hermes/
├── plugin.yaml                        # Hermes plugin manifest (strict declarations)
├── __init__.py                        # Hermes entry point exposing register(ctx)
├── pyproject.toml                     # Python >=3.11 packaging & dependencies
├── README.md                          # Setup, architecture, and VPS guide
├── docs/
│   └── superpowers/
│       └── specs/
│           └── 2026-12-06-living-hermes-design.md
├── living_hermes/
│   ├── __init__.py
│   ├── config.py                      # Typed Pydantic config matching plugin.yaml config_schema
│   ├── models.py                      # Core domain types (Signal, OpenLoop, ProbeRecipe, Decision, ActionProposal)
│   ├── storage/
│   │   ├── __init__.py
│   │   ├── db.py                      # Profile-scoped SQLite WAL via plugin_db("living-hermes") + standalone fallback
│   │   └── repositories.py            # Clean CRUD repositories for all tables
│   ├── capability_watcher/
│   │   ├── __init__.py
│   │   └── watcher.py                 # Registry SHA-256 fingerprinting & dynamic source add/remove detection
│   ├── probes/
│   │   ├── __init__.py
│   │   ├── schema.py                  # Declarative ProbeRecipe schema & read-only validator (no eval/exec)
│   │   ├── compiler.py                # One-shot LLM compiler + auto-heal recompiler
│   │   ├── runner.py                  # Zero-LLM deterministic poller, cursor management & entity extraction
│   │   └── entities.py                # Deterministic regex/date/currency/domain/location extractor
│   ├── signals/
│   │   ├── __init__.py
│   │   └── bus.py                     # Unified SignalBus (probe deltas + omnichannel conversation hooks)
│   ├── loops/
│   │   ├── __init__.py
│   │   └── manager.py                 # Open Loop lifecycle (create, match, snooze, resolve, follow-up scheduling)
│   ├── memory_bridge/
│   │   ├── __init__.py
│   │   └── bridge.py                  # Native Hermes memory/Holographic reader + cached micro user_card
│   ├── decision/
│   │   ├── __init__.py
│   │   ├── engine.py                  # DecisionEngine protocol + types
│   │   ├── context_packer.py          # Strict context budgeter for Jev's compact context window
│   │   ├── jev_engine.py              # Primary Jev (typesafe-sdk) System One implementation
│   │   ├── fallback_engine.py         # Pluggable fallback (Hermes light LLM / heuristic) + circuit breaker
│   │   └── policy_gate.py             # Configurable per-category autonomy & confidence threshold gate
│   ├── investigator/
│   │   ├── __init__.py
│   │   ├── runner.py                  # System 2 bounded multi-step investigator using Hermes tools
│   │   ├── formatter.py               # Dots-style synthesis contract (facts, gaps, action, self-follow-up)
│   │   └── executor.py                # Safe autonomous action execution + immutable audit logging
│   ├── delivery/
│   │   ├── __init__.py
│   │   ├── router.py                  # Omnichannel outbound router (last_active, urgency overrides, graceful UI)
│   │   └── feedback.py                # Cross-channel inbound reply/approval/mute interpreter
│   ├── scheduler.py                   # Idempotent background tick loop with lock & daily budget enforcement
│   └── commands.py                    # Hermes CLI (`hermes living ...`) & chat slash commands (`/living ...`)
└── tests/
    ├── conftest.py                    # Mock Hermes PluginContext, fake MCPs, temp SQLite DB
    ├── test_manifest_compliance.py    # Verifies plugin.yaml <-> register(ctx) exact match
    ├── test_capability_watcher.py     # Dynamic MCP/tool addition & removal drift tests
    ├── test_probes.py                 # Compilation, zero-LLM polling, dedupe, circuit breaker & auto-heal
    ├── test_context_packer.py         # Hard size caps & deterministic top-K loop selection
    ├── test_decision_and_policy.py    # Jev SDK contract, fallback, autonomy threshold boundaries
    ├── test_loops_and_signals.py      # Cross-source Open Loops (email cinema ticket + chat DETRAN-MA)
    ├── test_investigator.py           # Bounded System 2 run, Dots format, audit log, shadow mode
    └── test_omnichannel_delivery.py   # Multi-channel routing, approval replies, cross-channel learning
```

### Manifest Contract (`plugin.yaml`)
- `name: living-hermes`
- `version: "0.1.0"`
- `requires_hermes: ">=0.22.0"`
- `requires_env`: optional `TYPESAFE_API_KEY` (documented clearly; plugin degrades gracefully via fallback engine if unset)
- `provides_tools`: `living_status`, `living_manage_loops`, `living_manage_autonomy`
- `provides_hooks`: `on_session_start`, `on_session_end`, `pre_llm_call`, `post_llm_call`, `post_tool_call`
- `provides_commands`: `living` (slash command `/living` via `ctx.register_command` across CLI & all gateway sessions, and CLI subcommand `hermes living` via `ctx.register_cli_command`)
- `config_schema`: declarative schema for mode, budgets, quiet hours, Jev settings, autonomy policies, and channel routing.
- **Persistent State Rule:** All durable files and SQLite databases live exclusively under `plugin_data_dir("living-hermes")` / `plugin_db("living-hermes")` — never inside the plugin install directory.
- **Background Scheduler Lifecycle:** Starts lazily and idempotently on `register(ctx)` / `on_session_start` (when running in gateway/daemon mode) with SQLite lease locking and clean shutdown via `atexit` / optional gateway stop hooks if exposed by the active Hermes version.

---

## 3. Cognitive Architecture: 3 Layers ("Compile-Once, Decide-Fast, Act-Deep")

```mermaid
flowchart TD
    subgraph L0["Layer 0: Zero-LLM Universal Ingestion"]
        CW["CapabilityWatcher<br/>(Tool/MCP SHA-256 diff)"] --> PC["ProbeCompiler<br/>(1-shot LLM -> YAML Recipe)"]
        PC --> PR["ProbeRunner<br/>(Deterministic Python, 0 LLM tokens)"]
        CH["Omnichannel Hooks<br/>(Telegram, WhatsApp, Discord, CLI, etc.)"] --> SB["Unified SignalBus"]
        PR --> SB
        MB["MemoryBridge<br/>(Hermes / Holographic -> cached user_card)"]
    end

    subgraph L1["Layer 1: System 1 Decision Layer (Jev)"]
        SB --> CP1["ContextPacker<br/>(Hard cap ~1500 chars)"]
        LM["OpenLoopManager<br/>(Top-K matched loops)"] --> CP1
        MB --> CP1
        CP1 --> G1["Gate 1: Jev Triage<br/>(Choice / Score / Noul)"]
        G1 -- "creates_or_updates_loop" --> LM
        G1 -- "ignore / defer" --> STOP1["Store & Wait"]
    end

    subgraph L2["Layer 2: System 2 Investigator & Policy Gate"]
        G1 -- "investigate_now / urgent" --> INV["HermesInvestigator<br/>(Bounded tools + Hermes Memory)"]
        INV --> CP2["ContextPacker (Gate 2)"]
        CP2 --> G2["Gate 2: Jev Policy & Delivery Gate"]
        G2 -- "Auto-execute approved" --> EXEC["Autonomous Executor + AuditLog"]
        G2 -- "Ask approval / Notify" --> DEL["Omnichannel Router<br/>(Shadow or Live)"]
        EXEC --> DEL
        INV -- "Self-follow-up" --> LM
    end

    DEL -- "User reply / feedback on any channel" --> FB["Cross-Channel Feedback"]
    FB --> LM
    FB --> EXEC
```

---

## 4. Layer 0: Dynamic Discovery, Compiled Probes & Unified SignalBus

### 4.1 Dynamic Capability Watcher (`capability_watcher/`)
Because Hermes users continuously add and remove MCP servers, tools, and skills:
- On gateway startup and on a low-frequency tick (default every 15 minutes), `CapabilityWatcher` computes a deterministic SHA-256 fingerprint of `(tool_name, toolset, parameter_schema_hash)` across all active Hermes tools.
- **New source detected:** Filters tools with read-like semantics (excluding write/destructive verbs such as `send`, `delete`, `create`, `update`, `post`, `drop`, `exec`, `write`, `remove` unless explicitly whitelisted by the user) and queues them for single-shot compilation by `ProbeCompiler`.
- **Removed source detected:** Marks associated probes as `paused_missing_tool` without throwing errors or losing historical cursors (if the MCP comes back later, the probe resumes seamlessly).

### 4.2 Declarative Compiled Probes (`probes/`)
- **Strict Safety Boundary:** The LLM **never** emits executable Python or shell scripts. `ProbeCompiler` produces a Pydantic-validated `ProbeRecipe` (stored as JSON/YAML in SQLite):
  - `probe_id`, `tool_name`, `source_kind` (`email`, `calendar`, `repo`, `tasks`, `feed`, `custom`)
  - `args_template`: static JSON args with safe placeholder substitution (`{{cursor}}`, `{{since_iso}}`, `{{now_iso}}`, `{{limit}}`)
  - `items_path`: dot/bracket path into the tool's JSON output (e.g., `messages` or `data.items`)
  - `field_map`: mapping for `id`, `title`, `body`, `actor`, `timestamp`, `url`
  - `cursor_strategy`: `timestamp` | `opaque_token` | `id_set`
  - `poll_interval_seconds`: bounded between `60` and `86400`
- **Verification before activation:** During compilation, `ProbeCompiler` runs one dry-run call against the live read-only tool, validates that `items_path` and `field_map` extract structured items cleanly, and only then activates the probe.
- **Zero-LLM Execution:** `ProbeRunner` executes due recipes directly via Hermes's tool invoker, filters already-seen item hashes in SQLite (`seen_items`), runs deterministic regex/parser extraction (`entities.py` for dates, deadlines, amounts, domains, locations), and emits normalized `Signal` objects to `SignalBus`.
- **Error Handling & Auto-Heal:**
  - Auth/permission errors (`401`, `403`, token expired): immediately pause probe (`paused_auth_error`) and emit a single high-priority auth alert so it never burns LLM calls trying to heal an expired token.
  - Schema/extraction errors: exponential backoff; after 3 consecutive failures, enters `healing` state and invokes `ProbeCompiler` once to recompile against the updated tool schema. If healing fails twice, pauses as `disabled_error` and surfaces in `/living status`.

### 4.3 Unified SignalBus & Cross-Source Open Loops (`signals/` & `loops/`)
- **Every signal enters the same pipeline:**
  - Probe deltas (e.g., a cinema ticket purchase email for `16/12 18:30` in São José de Ribamar; a Hostinger domain renewal email; a Greenn/xGrow shutdown notice; a GitHub PR review request).
  - Omnichannel conversation turns captured via Hermes hooks (`post_llm_call` / `on_session_end`) from **any** channel (e.g., discussing waiting for the DETRAN-MA edital in Telegram, or waiting for USD exchange rate to drop in CLI).
- **Open Loops (`open_loops` table):**
  - Can be spawned or updated by *any* signal (not limited to chat).
  - Fields: `id`, `topic`, `kind` (`web_watch` | `deadline` | `event_prep` | `follow_up` | `price_watch` | `custom`), `summary`, `entities_json`, `origin_source`, `origin_channel`, `due_at`, `next_check_at`, `expires_at`, `status` (`open` | `snoozed` | `resolved` | `expired`), `check_count`.
  - When `next_check_at <= now`, the scheduler emits a synthetic `loop_due` signal into Gate 1 so Jev decides whether to wake System 2 for a fresh check (e.g., checking the web for the DETRAN-MA edital, or checking return transport logistics days before the cinema date).

### 4.4 Native Memory Bridge (`memory_bridge/`)
- Does **not** duplicate Hermes's memory subsystem.
- Reads directly from Hermes's active memory provider (Holographic, Memory Wiki, or default Hermes memory) through Hermes's context/tool surface.
- Maintains a cached **micro `user_card`** (hard cap: 250 characters, e.g., `"Base: São Bento-MA; Projetos: HJ Soluções, PAES; Interesses: concursos MA, automação"`) refreshed only when memory content changes or at most once per 24 hours, so Layer 1 stays both personalized and token-lean.

---

## 5. Layer 1: System 1 Decision Engine with Jev (`decision/`)

### 5.1 Strict Context Budgeting (`ContextPacker`)
Because Jev has a significantly smaller context window than generative LLMs, **every** Jev call passes through `ContextPacker` with an enforced budget (`jev_max_state_chars`, default `1500` chars / ~375–420 tokens) and deterministic pre-filtering:

#### Gate 1 Payload (Signal & Loop Triage)
| Field | Hard Cap | Construction Method |
|---|---|---|
| `signal` | 550 chars | `{source, kind, ts, actor, title (<=100), snippet (<=350), entities (<=5 items)}` |
| `matched_loops` | 450 chars | Top 3–5 active loops selected deterministically by entity/keyword overlap + nearest `due_at`, formatted 1 line each (`"id\|kind\|topic\|due"`) |
| `user_card` | 250 chars | Cached compact summary from Hermes/Holographic memory |
| `matched_prefs` | 200 chars | Only mute/autonomy/priority rules matching current `actor`, `source`, or `entities` (max 3 rules) |
| `clock` | 50 chars | `{local_iso, weekday}` |

#### Gate 2 Payload (Autonomy Policy & Delivery Gate)
| Field | Hard Cap | Construction Method |
|---|---|---|
| `finding` | 500 chars | 2–3 sentence structured summary from System 2 (never raw search dumps) |
| `proposed_action` | 350 chars | `{category, tool_name, target (<=100), reversible, summary (<=150)}` or `null` |
| `delivery_ctx` | 250 chars | `{local_hour, quiet_hours, sent_today, daily_cap, hrs_since_topic_msg, last_channel}` |
| `evidence` | 150 chars | `{confirmed_facts, unconfirmed_gaps, has_deadline}` |
| `matched_prefs` | 250 chars | Matching user feedback/autonomy overrides for this topic/category |

If serialized state exceeds `jev_max_state_chars`, `ContextPacker` deterministically trims in priority order (`matched_prefs` -> `matched_loops` count -> `signal.snippet`) and never sends oversized payloads to Jev.

### 5.2 Jev Primitives (`JevDecisionEngine`)
Uses `typesafe-sdk` (`TypeSafeClient.system_one`) with typed `Choice`, `Score`, and `Noul` questions:

- **Gate 1 Questions:**
  - `creates_or_updates_loop`: `Noul()`
  - `loop_kind`: `Choice(["none", "web_watch", "deadline", "event_prep", "follow_up", "price_watch"])`
  - `worth_investigating`: `Noul()`
  - `relevance`: `Score(min_val=0.0, max_val=1.0)`
  - `urgency`: `Choice(["ignore", "defer", "investigate_now", "urgent_interrupt"])`
- **Gate 2 Questions:**
  - `should_notify_now`: `Noul()`
  - `notification_value`: `Score(min_val=0.0, max_val=1.0)`
  - `action_risk`: `Choice(["read_only", "low_risk_internal", "external_reversible", "high_risk_irreversible"])`
  - `auto_execute_safe`: `Noul()` (returns calibrated probability used directly against the user's confidence threshold!)

### 5.3 Pluggable Fallback & Resilience
- All decision calls go through the `DecisionEngine` protocol.
- Primary: `JevDecisionEngine` (requires `TYPESAFE_API_KEY`).
- Fallback: `FallbackDecisionEngine` (uses Hermes's configured lightweight/default LLM with strict JSON schema constrained to the exact same decision fields, or deterministic heuristic fallback if offline).
- Circuit breaker: 3 consecutive Jev timeouts/5xx errors shift traffic to fallback for 5 minutes and automatically probe Jev again afterward.

### 5.4 Configurable Maximum Autonomy (`PolicyGate`)
Each action category has an explicit user policy in `config.yaml`:

```yaml
autonomy:
  default_policy: ask
  categories:
    read_research:
      policy: auto
      min_confidence: 0.60
    internal_notes:
      policy: auto
      min_confidence: 0.85
    draft_reply:
      policy: ask          # User can flip to "auto"
      min_confidence: 0.90
    inbox_triage:
      policy: ask          # User can flip to "auto"
      min_confidence: 0.92
    git_issue_pr:
      policy: ask          # User can flip to "auto"
      min_confidence: 0.92
    external_send:
      policy: ask
      min_confidence: 0.97
    destructive:
      policy: deny
```

**Execution Rule:** An action executes autonomously **if and only if**:
1. Plugin mode is `live` (never executes side-effect actions in `shadow` mode);
2. Category policy is `auto`;
3. `action_risk != "high_risk_irreversible"` (unless user explicitly overrides a specific category);
4. Jev's calibrated probability for `auto_execute_safe` >= `min_confidence`.

Otherwise, if `policy == "ask"` (or confidence falls short), Living Hermes creates a `PendingApproval` record and sends a concise confirmation request to the user.

---

## 6. Layer 2: System 2 Investigator, Dots-Style Synthesis & Execution (`investigator/`)

### 6.1 Bounded Autonomous Investigation
- Wakes up **only** when Gate 1 returns `investigate_now` or `urgent_interrupt`.
- Pulls full relevant context from Hermes's active memory provider (Holographic/default) + related Open Loop history.
- Runs a bounded tool-use loop (`max_investigation_steps`, default `6`, hard timeout `90s`) using Hermes's real registered tools (web search, read-only MCPs, DNS/CLI checks, etc.) to gather concrete answers *before* bothering the user.
- **Examples of expected behavior:**
  - *Cinema ticket email* -> reads home city from Hermes memory -> calculates movie end time -> searches bus/ferry return schedules -> warns days ahead with concrete options.
  - *DETRAN-MA chat Open Loop* -> checks web periodically -> detects edital publication -> cross-references competing exams & user's city -> delivers structured briefing with deadlines and links.
  - *Domain renewal email* -> recalls user's USD preference -> checks registrar auto-renew policy, live DNS, and alternative registrar price -> schedules a follow-up check if still pending.

### 6.2 Dots-Style Quality Contract (`formatter.py`)
Every investigator output populates a structured `InvestigationResult` before rendering natural prose:
1. **Concrete Value (`facts` & `links`):** Dates, numbers, prices, schedules, and direct URLs.
2. **Honest Uncertainty (`unconfirmed_gaps`):** Explicitly states what could *not* be verified (e.g., *"Não consegui confirmar se a renovação automática está ligada"*).
3. **Actionability (`recommended_next_step` or `executed_action` / `approval_request`):** Clear next move or opt-out (*"Se já migrou, pode ignorar"*).
4. **Self-Follow-Up (`next_check_at`):** Optionally schedules the next check on the Open Loop (*"Se ainda estiver pendente, confiro de novo no dia 21"*).

### 6.3 Audit Log (`executor.py`)
Every autonomous action (and every approved action) writes an immutable row in `audit_log`: timestamp, loop/signal ID, category, tool name, sanitized arguments, Jev confidence score, execution result, and reversal/undo instructions.

---

## 7. Omnichannel Gateway Delivery & Cross-Channel Learning (`delivery/`)

Living Hermes is **completely channel-agnostic**, working seamlessly across every messaging platform connected to Hermes's Gateway (Telegram, WhatsApp, Discord, Slack, Signal, Matrix, CLI, Desktop, etc.):

1. **Universal Inbound Observation:** Standard Hermes plugin hooks (`on_session_start`, `pre_llm_call`, `post_llm_call`, `post_tool_call`, `on_session_end`) fire uniformly across CLI and every gateway platform. They record channel activity (`channel_id`, `platform`, `last_seen_at`, `supports_buttons`) and feed the unified `SignalBus` and `FeedbackInterpreter` regardless of which channel the user used.
2. **Smart Outbound Routing:**
   - Default strategy `last_active`: delivers to whichever channel the user most recently interacted on.
   - Configurable overrides: `urgent_channels` (e.g., mobile platforms like Telegram/WhatsApp for `urgent_interrupt`), `broadcast_channels`, or `pinned_channel`.
   - **Graceful Degradation:** Renders interactive approve/reject/snooze buttons on platforms that support them (e.g., Telegram/Discord) and clean short-text reply hints (`"pode fazer"`, `"cancelar"`, `"já resolvi"`, `"silenciar"`) on plain-text channels (e.g., WhatsApp/Signal/CLI).
3. **Cross-Channel Learning:** Feedback given on *any* channel applies globally:
   - *"já resolvi"* -> closes the Open Loop across all channels.
   - *"não avisa mais disso"* -> inserts a preference rule injected into Jev's `matched_prefs` on future signals.
   - *"pode fazer sozinho da próxima vez"* -> proposes upgrading that action category's autonomy policy.
   - *"pode fazer"* / button click -> executes the matching `PendingApproval` and replies with the result + audit ID.

---

## 8. Data Model (SQLite WAL via `plugin_db("living-hermes")`)

All persistent tables live inside `<hermes_home>/plugin-data/living-hermes/`:
- `capability_snapshots`: `(id, fingerprint_sha256, tools_json, detected_at)`
- `probes`: `(probe_id, tool_name, source_kind, recipe_json, cursor_value, status, consecutive_failures, last_run_at, next_run_at, updated_at)`
- `seen_items`: `(probe_id, item_hash, first_seen_at)` — indexed for O(1) delta deduplication
- `signals`: `(signal_id, source, kind, channel_id, payload_json, entities_json, gate1_json, status, created_at)`
- `open_loops`: `(loop_id, topic, kind, summary, entities_json, origin_source, origin_channel, due_at, next_check_at, expires_at, status, check_count, updated_at)`
- `pending_approvals`: `(approval_id, loop_id, category, tool_name, args_json, summary, jev_confidence, channel_id, status, expires_at, created_at)`
- `audit_log`: `(audit_id, approval_id, mode, category, tool_name, args_json, jev_confidence, outcome, result_summary, reversal_hint, created_at)`
- `preferences`: `(pref_id, scope, match_pattern, rule_type, instruction, origin_channel, created_at)`
- `channel_activity`: `(channel_id, platform, last_seen_at, supports_buttons, metadata_json)`
- `budget_usage`: `(date_key, jev_calls, llm_investigations, notifications_sent, autonomous_actions)`

---

## 9. Safeguards, Budgets, Error Handling & CLI/Chat UX

### Safeguards & Budgets
- **Shadow Mode by Default:** Fresh installs start in `mode: shadow`. Probes run, Jev decides, and System 2 can optionally run dry-run investigations, recording everything in SQLite (`hermes living shadow`) without sending unsolicited messages or executing side-effect actions until the user runs `hermes living mode live` (or `/living mode live`).
- **Hard Daily Caps:** Configurable limits for `max_jev_calls_per_day` (default `500`), `max_investigations_per_day` (default `25`), and `max_notifications_per_day` (default `8`), with a reserved safety quota (`2`) exclusively for `urgent_interrupt`.
- **Quiet Hours & Cooldowns:** Configurable timezone + quiet hours (default `22:30–07:30`, bypassed only by `urgent_interrupt` if enabled) + per-topic cooldown (`min_hours_between_topic_messages`, default `12h`).
- **Idempotent Scheduler Lock:** SQLite lease lock prevents duplicate ticks or double notifications across gateway restarts or multiple workers.

### Commands (CLI + Omnichannel Slash Commands)
- **CLI (`hermes living ...`):**
  - `hermes living setup` — One-command discovery, probe compilation, and initial memory card warmup.
  - `hermes living status` — Mode, Jev health, active probes, open loops count, today's budget usage, last active channel.
  - `hermes living probes` — List probes, status, last delta, or trigger manual recompile/refresh.
  - `hermes living loops` — Inspect, snooze, or resolve Open Loops.
  - `hermes living shadow` — Review what Living Hermes *would* have notified/executed in Shadow Mode.
  - `hermes living audit` — Inspect immutable log of autonomous and approved actions.
  - `hermes living mode <shadow|live>` — Switch operational mode.
  - `hermes living autonomy` — View or adjust per-category policies and confidence thresholds.
- **Chat Slash Commands (`/living ...` on any channel):**
  - `/living status`, `/living loops`, `/living approve <id>`, `/living reject <id>`, `/living mode <shadow|live>`, `/living pause`, `/living resume`.

---

## 10. Local Testing Strategy (Windows) & VPS Verification

Because Hermes Agent runs on the user's VPS while development happens locally on Windows:
1. **Local Automated Test Suite (`pytest`):**
   - **Manifest & Registration Compliance:** Asserts `plugin.yaml` declares every tool, hook, and command registered by `register(ctx)`, and no undeclared capabilities exist.
   - **Dynamic Capability Drift Tests:** Simulates adding a new MCP tool (e.g., Notion/Gmail) and removing an existing one; verifies automatic incremental probe compilation and graceful pausing.
   - **Zero-LLM Probe & Auto-Heal Tests:** Verifies delta deduplication, cursor persistence, deterministic entity extraction, auth-error pause (no heal loop), and schema-drift single-shot recompile.
   - **ContextPacker Budget Tests:** Fuzzes huge email bodies, 100+ Open Loops, and long memory dumps; proves serialized payloads *never* exceed `jev_max_state_chars` and prioritize matching loops.
   - **Jev Contract & Autonomy Policy Gate Tests:** Mocked `typesafe-sdk` tests covering `Choice`/`Score`/`Noul`, confidence boundary checks (e.g. `0.89` -> ask vs `0.90` -> auto), fallback circuit breaker, and Shadow Mode non-execution guarantee.
   - **End-to-End Scenario Tests:** Replays the exact Dots benchmark scenarios (cinema ticket email + home location memory -> return transport warning; cross-chat DETRAN-MA Open Loop -> web watch finding; domain renewal + DNS + follow-up; xGrow shutdown email).
   - **Omnichannel Tests:** Verifies routing to last active channel, button vs plain-text degradation, and cross-channel feedback resolution.
2. **VPS Deployment & Verification Checklist:**
   - Install via `hermes plugins install <repo>` (or local path on VPS).
   - Run `hermes plugins validate /path/to/living-hermes --install-deps` and `hermes plugins doctor`.
   - Run `hermes living setup`, observe 24h in Shadow Mode via `hermes living shadow`, then switch to `hermes living mode live`.
