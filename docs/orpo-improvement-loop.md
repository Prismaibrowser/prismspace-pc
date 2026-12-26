# Agent Swarm & ORPO Improvement Loop

PrismSpace includes an end-to-end, governance-gated improvement loop for Agent Swarm and ORPO preference collection:

1. **Structured Tracing (`run_traces`, `run_summaries`)**
   - Every run captures step-ordered, monotonically sequenced events (`run_started`, `model_selected`, `tool_call`, `tool_result`, `retry`, `verification`, `user_feedback`, `run_ended`) linked to `run_id`.
   - Secrets (`sk-*`, `Bearer ...`, URL credentials, API keys, private key blocks, cookie/token JSON fields) are redacted in both runtime JSONL (`RUNTIME_EVENTS_PATH`) and SQLite before persistence and API display.
   - Trace storage stays bounded to the most recent 250 runs (`MAX_TRACE_RUNS`).
   - Missing token counts or cost figures remain explicitly `null` (`None`) rather than fabricated.

2. **Evaluations & Provenance (`run_evaluations`)**
   - Evaluations record `score`, `passed`, `reason`, `evaluator`, `evaluator_version`, and `provenance_kind` (`deterministic`, `user_feedback`, or `hybrid_local`).
   - Verifiable signals (terminal run status, `tool_errors == 0`, workspace test/check exit status, policy blocks, non-empty output) are evaluated independently from subjective operator feedback.

3. **Validated Preference Pairs & Leakage-Free Splits (`preference_pairs`)**
   - `{prompt, chosen, rejected}` records require a defensible comparison (`user_correction`, `user_pair`, `verified_retry_contrast`, `replay_verified_contrast`, or `curated_import`).
   - Failed runs or positive feedback without an explicit distinct rejected response never fabricate synthetic ORPO preference pairs.
   - Records are redacted, validated, deduplicated by SHA-256 `content_hash`, and assigned deterministically by `prompt_group_hash` into `train` (~70%), `validation` (~20%), and `holdout` (~10%) splits so identical prompt groups never leak across splits.

4. **Isolated Replay & Human Promotion Gate (`improvement_candidates`)**
   - Replay simulations run through `IsolatedReplaySandbox` (`MOCKED_SAFE_TOOLS` only) and block external or destructive tools (`terminal`, `send_email`, `write_file`, `github_create_pr`, `write_query`, etc.).
   - Candidates are benchmarked against the active baseline across representative failed cases, passing regression cases, and held-out preference pairs.
   - Any regression drop or failure to improve fails the gate (`evaluation_failed`) and is blocked from promotion.
   - Candidates that pass (`candidate_available`) still require explicit human approval via `POST /api/orpo/candidates/{id}/promote` (or the **Eval & ORPO** UI panel).

5. **Model Training Prerequisites & Safeguards (`train_reward_orpo.py`)**
   - Runtime scoring runs CPU-only (`hybrid_local` + deterministic checks) and does **not** load LoRA `.safetensors` weights on CPU. The UI explicitly displays this capability status.
   - `--dry-run` validates schemas, split sizes, and zero prompt overlap without requiring CUDA or downloading base weights.
   - Candidate training writes only to isolated candidate directories (`model/Prismspace_model/orpo/candidates/...`) and refuses to overwrite active `model/Prismspace_model/orpo/artifacts/` without explicit `--allow-overwrite-active`.
   - Live ORPO fine-tuning requires a dedicated CUDA GPU host, PyTorch with CUDA, `trl`, `peft`, and a local licensed base model (`--model-path`).

## Local Verification Commands

```bash
# Backend ORPO loop, redaction, replay, and FastAPI endpoint tests (CPU-only)
python -m unittest backend/tests/test_orpo_loop.py -v

# Full Python CI checks (CPU-only)
python -m compileall -q backend model scripts
python -m pytest backend/test_react_loop.py backend/test_self_correction.py -q
python -m unittest discover -s backend/tests -v
python -m unittest model/evaluation/test_pipeline.py

# ORPO trainer CPU dry-run verification against an exported split directory
python model/Prismspace_model/orpo/train_reward_orpo.py --export-runtime-splits --dry-run

# Frontend checks
npm run lint
npx tsc --noEmit
node --test tests/*.test.mjs
npm run build
```
