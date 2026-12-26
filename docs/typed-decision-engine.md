# LAYA-Inspired Typed Execution Decision Engine

PrismSpace uses a staged, Pydantic-validated typed decision engine in front of LangGraph agent orchestration to size workers, prevent false parallelization, skip unnecessary browser/planning calls on direct single-turn tasks, and block futile retries — while keeping all existing safety gates authoritative and default desktop installers lightweight.

## Official LAYA References
- **Main documentation**: https://nandhakishorm.github.io/laya/
- **Source repository**: https://github.com/NandhaKishorM/laya (`Apache-2.0`, target package `laya==0.6.0`)
- **Schema-driven decisions**: https://nandhakishorm.github.io/laya/structured/
- **Routing & checkpoints**: https://nandhakishorm.github.io/laya/routing/
- **Benchmarks & staged adoption**: https://nandhakishorm.github.io/laya/benchmarks/ and https://nandhakishorm.github.io/laya/staged-adoption/

> **Honest distinction**: LAYA is a non-autoregressive System-1 transformer decision model (`convaiinnovations/laya`, `convaiinnovations/laya-multilingual`, `convaiinnovations/laya-typed-decisions`). PrismSpace's default lightweight path uses deterministic structural rules plus existing sklearn/FAISS routers — it is **not** LAYA and never claims LAYA's transformer behavior when LAYA is absent or disabled. Actual LAYA integration runs via [typed_decision_adapter.py](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/backend/typed_decision_adapter.py) only when explicitly installed and enabled.

---

## Staged Architecture

```text
User Task
  │
  ▼
Authoritative Safety & Permission Checks (_check_approval_with_reason)
  │
  ▼
Context Prep (max_input_chars check + truncation flag) & Bounded LRU Cache
  │
  ▼
Stage A: Lightweight Deterministic Decision Layer (backend/decision_engine.py)
  ├── Clear decision ──────────────────────► TypedExecutionDecision (Pydantic)
  │
  └── Uncertain / Borderline
        │
        ▼
Stage B (Opt-In): External Local LAYA Checkpoint (laya_enabled=True, CPU)
  ├── Valid & confident (answer_confidence)► TypedExecutionDecision (Pydantic)
  │
  └── Disabled -> Stage B1 (Bundled Default):
        Pure-NumPy Teacher-Distilled Multi-Head Classifier (~123 KB .npz)
        ├── Confident (calibrated softmax) ► TypedExecutionDecision (lightweight_model)
        └── Uncertain / Low Confidence / Timeout / Error (Abstain)
              │
              ▼
Stage C: Existing PrismSpace Router & Planner Fallback (model_inference.py)
  │
  ▼
Deterministic Worker Policy & LangGraph Orchestrator (langgraph_swarm.py)
```

---

## Typed Decision Schema (`TypedExecutionDecision`)

All decisions are returned in a single pass and strictly validated (`extra="forbid"`):

| Field | Decision Type | Domain / Range | Purpose |
|---|---|---|---|
| `task_category` | `choice` | `simple_question`, `coding`, `research`, `planning`, `multi_step_execution`, `tool_operation`, `data_analysis`, `creative_task`, `uncertain` | Primary task routing class |
| `task_complexity` | `score` | `0..4` integer | Complexity tier (`0` trivial direct reply -> `4` coordinated multi-agent task) |
| `requires_parallelization` | `noul` (`bool`) | `true \| false` | Whether genuinely independent subtasks benefit from parallel workers |
| `requires_decomposition` | `noul` (`bool`) | `true \| false` | Whether subtasks or sequential stages must be planned |
| `requires_specialist` | `noul` (`bool`) | `true \| false` | Whether Architect/Builder/MCP/Verifier roles are needed |
| `requires_human_review` | `noul` (`bool`) | `true \| false` | Risk / approval flag (conservative `0.35` LAYA threshold + authoritative rules) |
| `retry_recommendation` | `choice` | `no_retry`, `retry_same_config`, `retry_corrected_plan`, `escalate_router`, `request_human_review` | Recovery & failure-classification strategy |

---

## Optional LAYA Installation & Local Checkpoints

Default installers (`.exe`, `.deb`, `.rpm`) explicitly **exclude** `laya`, `torch`, `transformers`, `huggingface_hub`, `vegaml`, and model checkpoints (see `scripts/package-desktop-backend.py` and `backend/requirements.txt`). A 421M-parameter ModernBERT checkpoint (`convaiinnovations/laya-typed-decisions`) + PyTorch would otherwise bloat every installer by several gigabytes.

To enable real local LAYA inference on desktop or server in an isolated `.typed-decision-venv` (leaving `.desktop-python` clean):

```bash
# Install CPU-only laya==0.6.0 environment & download convaiinnovations/laya-typed-decisions (~846 MB)
python scripts/setup-typed-decision.py

# Validate & fit held-out confidence thresholds (writes backend/.typed_decision_calibration.json)
HF_HUB_OFFLINE=1 .typed-decision-venv/bin/python backend/benchmarks/calibrate_typed_decision.py --checkpoint .typed-decision-checkpoints/typed-decisions --threads 4
```

Then open **Settings -> Decision Engine**:
1. Enable **Enable typed decision optimization** (on by default).
2. Enable **Enable optional local LAYA backend**.
3. Enter the **Local LAYA checkpoint directory** (for example `.typed-decision-checkpoints/typed-decisions`). Automatic downloads remain disabled at runtime (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`).

To remove optional LAYA dependencies later:

```bash
rm -rf .typed-decision-venv .typed-decision-checkpoints backend/.typed_decision_calibration.json
```

---

## Safety, Calibration & Abstention

- **Authoritative safety**: [model_inference.py](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/backend/model_inference.py) (`_check_approval_with_reason`) and user-configured `human_in_loop` are enforced unconditionally. The decision engine can recommend `requires_human_review=True`, **never** downgrade risk checks, bypass tool approvals, execute tools, or change user-selected models/API keys.
- **Explicit `worker_mode` respect**: Manual worker counts (`worker_mode="manual"`) are never overridden; `auto` mode clamps `actual_workers` cleanly within `[1, requested_max_agents]`.
- **Abstention & uncertainty**: Decisions abstain (`abstained=True`, `fallback_occurred=True` -> existing PrismSpace router) whenever input exceeds `max_input_chars`, LAYA `answer_confidence` falls below `min_confidence`, `noul` probabilities sit near `0.5`, checkpoint files are missing, or inference times out/errors. No cloud LLM is ever called silently as a LAYA substitute.
- **Calibration**: `calibrate_decision_thresholds()` in [decision_engine.py](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/backend/decision_engine.py) fits ECE, Brier score, and confidence cutoffs on a separate validation set rather than hard-coding arbitrary thresholds as validated stats.

---

## Configuration Options (`settings_store.rs` / `desktop-settings.ts`)

| Setting | Default | Description |
|---|---|---|
| `enabled` | `true` | Enable/disable staged typed decision optimization |
| `laya_enabled` | `false` | Opt in to optional local `laya==0.6.0` inference |
| `laya_checkpoint_path` | `null` | Explicit local directory for LAYA checkpoint |
| `max_input_chars` | `2000` | Summary cap before marking `truncated=True` & abstaining |
| `cpu_threads` | `2` | Passed to `LAYA_THREADS` on CPU inference |
| `timeout_ms` | `800` | Bounded execution timeout for optional LAYA forward pass (`50..60000` ms; set `>= 10000` ms for CPU LAYA inference) |
| `min_confidence` | `0.58` | Abstention threshold for LAYA `answer_confidence` (auto-overridden by calibrated `backend/.typed_decision_calibration.json` when present) |
| `cache_enabled` | `true` | Bounded LRU cache (`128` entries) keyed by text, schema & config |

---

## Real Local `laya==0.6.0` Checkpoint Calibration & Held-Out Accuracy

Validated offline (`HF_HUB_OFFLINE=1`) against the real 846 MB `convaiinnovations/laya-typed-decisions` checkpoint via [calibrate_typed_decision.py](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/backend/benchmarks/calibrate_typed_decision.py) (`torch==2.16.0+cpu`, 4 CPU threads):

- **Cold checkpoint load time**: `38,849.7 ms` (~38.85 s); **Peak traced allocation**: `185.57 MB` (`190,027.14 KB`).
- **Warm CPU inference latency**: `5,120.41 ms` avg across 8 held-out prompts (single non-autoregressive pass).
- **Calibration fit (`12` validation tasks)**: `brier_score = 0.27`, `ece = 0.2672`, fitted 9-class `task_category` threshold `0.25` (persisted to gitignored `backend/.typed_decision_calibration.json`, keeping binary `noul_decision = 0.58` and `human_review = 0.35`).
- **Held-out LAYA accuracy (`8` disjoint tasks)**: `75.0%` (`6/8`) raw top-1 accuracy; with calibrated abstention (`50.0%` abstained to Stage C router fallback), **`100.0%` (`4/4`) accuracy** on accepted Stage B decisions.

### Bundled Distilled Pure-NumPy Stage B1 (`distilled_decision_weights.npz`)

For default lightweight installers (`.exe`, `.deb`, `.rpm` — with zero PyTorch/transformers bloat), [distill_typed_decision.py](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/scripts/distill_typed_decision.py) distills soft teacher probabilities from `convaiinnovations/laya-typed-decisions` across `116` curated prompts into a **122.74 KB** pure-NumPy hashed n-gram + structural multi-head classifier ([distilled_decision_model.py](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/backend/distilled_decision_model.py)):

- **Artifact footprint**: `122.74 KB` (`float16` weights in compressed `.npz`), **0 MB extra runtime** (uses `numpy` already bundled for local voice).
- **Validation split (`n=20`)**: `val_raw_accuracy = 80.0%`, `brier_score = 0.1075`, `ece = 0.1631`, temperature `T = 0.45`, calibrated threshold `0.58`.
- **Held-out accuracy (`8` disjoint tasks)**: **`87.5%`** (`7/8`), avg CPU inference latency **`2.48 ms`** (~2,065× faster than CPU `ModernBERT-large`).

---

## Benchmark Results (3 Repeated Trials · 12 Held-Out Tasks · Real LAYA Stage B Active)

Executed via [benchmark_decision_engine.py](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/backend/benchmarks/benchmark_decision_engine.py) (`HF_HUB_OFFLINE=1 --laya-checkpoint .typed-decision-checkpoints/typed-decisions --trials 3`) through PrismSpace's real `create_agent` + LangGraph orchestration using deterministic mock LLM responses (15 ms RTT) paired with real CPU `laya-typed-decisions` inference whenever Stage A is uncertain:

| Metric | Baseline (Optimization Off, Manual-4) | Optimized (Stage A + Real LAYA Stage B, Auto) |
|---|---|---|
| **Task Success Rate** | `100.0%` (`1.0`) | `100.0%` (`1.0`) |
| **Decision Accuracy (Non-Ambiguous)** | N/A | `100.0%` (`1.0`) · Macro F1 `1.0` |
| **Average Workers / Run** | `4.0` | `1.5` (`-62.5%`) |
| **Total Provider / Model Calls** | `62` | `29` (`-53.2%`) |
| **Total Input Tokens (Reported)** | `68,298` | `24,087` (`-64.7%`) |
| **Total Output Tokens (Reported)** | `3,067` | `1,058` (`-65.5%`) |
| **Total Retries** | `0` | `0` |
| **Average Run Latency** | `1528.9 ms` (`std 528.64 ms`) | `1060.87 ms` (`std 21.52 ms`) |
| **Decision Engine Overhead** | `0.207 ms` | `465.982 ms` (10/12 tasks `<1 ms` Stage A; ambiguous prompt -> ~5.3s CPU LAYA pass) |
| **Abstention Rate** | `100%` (legacy path) | `8.33%` (ambiguous `"handle this"` abstained in Stage B -> Stage C fallback) |
| **False Parallelization Rate** | `83.33%` | `0.0%` |
| **Unnecessary Worker Rate** | `75.0%` | `0.0%` |
| **Under-Provisioned Failures** | `0` | `0` |
| **Peak Benchmark Process Memory** | `268.87 MB` | `268.87 MB` |

> **Live provider status (`--mode live`)**: Running `--mode live --provider openai --model gpt-4o-mini --laya-checkpoint .typed-decision-checkpoints/typed-decisions` verified end-to-end orchestration reductions (`23` -> `15` HTTP calls, `4.0` -> `1.545` avg workers, `1.0` decision accuracy), while OpenAI, Groq, Gemini, and Anthropic keys in `backend/.env` returned `401`/`400` authentication errors and `ollama` is not installed locally — so `0` live completion tokens were returned by external APIs. Once a valid API key or local Ollama model is available, re-run with `--mode live --provider <provider> --model <model> --laya-checkpoint .typed-decision-checkpoints/typed-decisions`.

---

## CPU-Only Tests & Verification Commands

```bash
# Decision engine, schema validation, abstention, failure classification & API tests (CPU-only, no LAYA needed)
.desktop-python/bin/python -m unittest backend/tests/test_typed_decision_engine.py backend/tests/test_auto_and_approval.py -v

# Reproducible Baseline vs. Optimized benchmark with real offline LAYA Stage B
HF_HUB_OFFLINE=1 .typed-decision-venv/bin/python backend/benchmarks/benchmark_decision_engine.py --mode mock --laya-checkpoint .typed-decision-checkpoints/typed-decisions --trials 3
```
