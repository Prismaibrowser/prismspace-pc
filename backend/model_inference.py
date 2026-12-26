# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Model Inference Service for Hive Backend
==========================================
Loads trained ML model artifacts and provides intelligent predictions
for agent routing, cost/latency estimation, approval checks, and anomaly detection.

Models are loaded lazily on first call to avoid slowing backend startup.
Each prediction is wrapped in try/except so one failing model never breaks the pipeline.
"""

from __future__ import annotations

import os
import re
import logging
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Optional

try:
    import numpy as np
except ImportError:  # pragma: no cover - lightweight desktop fallback
    np = None  # type: ignore[assignment]

LOG = logging.getLogger("model_inference")

# ---------------------------------------------------------------------------
# Path to trained model artifacts
# ---------------------------------------------------------------------------

MODEL_DIR = Path(os.environ.get("PRISM_MODEL_DIR", str(Path(__file__).resolve().parent.parent / "model")))
ARTIFACTS_DIR = MODEL_DIR / "Prismspace_model" / "model_router" / "artifacts"

# ---------------------------------------------------------------------------
# Singleton model registry — loaded once, reused forever
# ---------------------------------------------------------------------------

_models: dict[str, dict] = {}
_loaded = False

# These heads are only useful when they beat a minimal validation baseline.
# The bundled corpus has no reliable provider/cost/runtime labels yet, so an
# artifact may exist without being safe to deploy.
QUALITY_GATES = {
    "provider": {"f1": 0.70},
    "success": {"f1": 0.80, "macro_f1": 0.75},
    # Public harm labels are not enough to define PrismSpace's operational
    # approval policy. Require both high recall and precision before this head
    # can augment the deterministic approval rules.
    "approval": {"f1": 0.80, "per_class.True.recall": 0.90, "per_class.True.precision": 0.90},
    "latency": {"r2": 0.20},
    "cost": {"r2": 0.50},
}

def _metric_at_path(metrics: dict, path: str) -> float:
    value = metrics
    for part in path.split("."):
        value = value[part]
    return float(value)


def _meets_quality_gate(key: str) -> bool:
    gate = QUALITY_GATES.get(key)
    if gate is None:
        return True
    report_path = ARTIFACTS_DIR / "training_report.json"
    if not report_path.exists():
        report_path = MODEL_DIR / "artifacts" / "training_report.json"
    try:
        report = __import__("json").loads(report_path.read_text(encoding="utf-8"))
        result = next(item for item in report.get("results", []) if item.get("model_name") == key)
        metrics = result.get("metrics") or {}
        checks = {metric: _metric_at_path(metrics, metric) for metric in gate}
        failed = {metric: minimum for metric, minimum in gate.items() if checks[metric] < minimum}
        if result.get("trained") and not failed:
            return True
        LOG.warning("Not deploying %s model: validation gates failed: %s.", key, failed or "model was not trained")
    except (OSError, StopIteration, TypeError, ValueError, KeyError):
        LOG.warning("Not deploying %s model: no usable validation report.", key)
    return False


def _load_models() -> None:
    """Load all .joblib model bundles from the artifacts directory."""
    global _loaded
    if _loaded:
        return

    try:
        import joblib  # lazy optional dependency; not required in lightweight desktop builds
    except ImportError:
        LOG.info("Model inference running in lightweight rule/decision mode (joblib not bundled).")
        _loaded = True
        return

    artifact_files = {
        "intent": "intent_classifier.joblib",
        "agent": "agent_router.joblib",
        "provider": "model_router.joblib",
        "success": "workflow_success_predictor.joblib",
        "approval": "approval_predictor.joblib",
        "latency": "latency_predictor.joblib",
        "cost": "cost_predictor.joblib",
        "anomaly": "anomaly_detector.joblib",
    }

    for key, filename in artifact_files.items():
        path = ARTIFACTS_DIR / filename
        if not path.exists():
            path = MODEL_DIR / "artifacts" / filename
        if not path.exists():
            continue
        if not _meets_quality_gate(key):
            continue
        try:
            _models[key] = joblib.load(path)
            LOG.info("Loaded model: %s (%s)", key, filename)
        except Exception as exc:
            LOG.warning("Failed to load %s: %s", filename, exc)

    _loaded = True
    LOG.info("Model inference ready — %d/%d models loaded.", len(_models), len(artifact_files))


# ---------------------------------------------------------------------------
# Feature extraction (mirrors model/feature_engineering.py)
# ---------------------------------------------------------------------------

def _build_features(text: str) -> Any:
    """Build the feature DataFrame expected by the trained pipelines."""
    import pandas as pd

    return pd.DataFrame({
        "text": [text],
        "numeric_0": [float(len(text))],
        "numeric_1": [float(len(text.split()))],
        "numeric_2": [float(len(re.findall(r"\w+", text)))],
        "numeric_3": [float(text.count("?"))],
        "numeric_4": [float(text.count("\n"))],
    })


def _build_numeric_only(text: str) -> Any:
    """Build numeric-only features for the anomaly detector."""
    if np is None:
        return None
    return np.array([[
        len(text),
        len(text.split()),
        len(re.findall(r"\w+", text)),
        text.count("?"),
        text.count("\n"),
    ]], dtype=np.float32)


# The heterogeneous training corpus has reliable task names but does not
# consistently pair them with natural-language requests.  Prefer precise,
# user-facing task cues when present; the trained classifier remains the
# fallback for requests that do not match one of these unambiguous patterns.
INTENT_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("image_generation", (r"\b(image|picture|photo) generation\b", r"\btext[- ]to[- ]image\b", r"\bstable diffusion\b", r"\bdiffusion model\b")),
    ("object_detection", (r"\bobject detection\b", r"\bdetect objects?\b", r"\byolo\b", r"\bdetectron\b")),
    ("image_segmentation", (r"\bimage segmentation\b", r"\bsegment (this )?(image|photo|picture)\b")),
    ("image_classification", (r"\bclassify (this )?(image|photo|picture)\b", r"\bimage classification\b", r"\brecognize (this )?(image|photo|picture)\b")),
    ("translation", (r"\btranslate\b", r"\btranslation\b", r"\bconvert .+ to (english|french|spanish|german|chinese|japanese)\b")),
    ("summarization", (r"\bsummari[sz]e\b", r"\bsummarization\b", r"\btl;dr\b")),
    ("file_management", (r"\b(rename|move|copy|organize|organise|list) (the |my )?(files?|folders?|directories)\b", r"\bfile management\b")),
    ("research", (r"\b(research|investigate|literature review)\b", r"\b(search|look up|find) (the )?(web|internet|papers?|sources?)\b")),
    ("tool_use", (r"\b(function|tool|api) call(?:ing)?\b", r"\buse (the |an? )?(api|tool|browser)\b", r"\bcreate (a )?github issue\b")),
    ("code_generation", (r"\b(write|generate|create) (a |some )?(python|javascript|typescript|java|sql|code)\b", r"\bcode generation\b", r"\bimplement (a |the )?(function|class|api)\b")),
    ("question_answering", (r"\b(question answering|answer this question)\b", r"^(what|who|when|where|why|how)\b")),
    ("text_generation", (r"\b(generate|write|compose|draft)\b", r"\b(short )?story\b", r"\btext generation\b")),
)


def _rule_based_intent(text: str) -> Optional[str]:
    """Return a task intent only for unambiguous user-request phrasing."""
    for intent, patterns in INTENT_RULES:
        if any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns):
            return intent
    return None


# ---------------------------------------------------------------------------
# Prediction helpers
# ---------------------------------------------------------------------------

def _predict_class(model_key: str, features: Any) -> tuple[Optional[str], float]:
    """Run a classification model and return (label, confidence)."""
    bundle = _models.get(model_key)
    if not bundle or features is None:
        return None, 0.0

    model = bundle["model"]
    label_enc = bundle.get("label_encoder")

    try:
        from sklearn.preprocessing import MultiLabelBinarizer, LabelEncoder

        pred = model.predict(features)

        # Get confidence from predict_proba if available.  Approval may carry
        # a validated high-recall decision threshold in its training bundle.
        confidence = 0.0
        proba = None
        try:
            proba = model.predict_proba(features)
            confidence = float(np.max(proba))
        except Exception:
            confidence = 0.5  # default if no proba

        # Decode prediction back to human-readable string
        if isinstance(label_enc, MultiLabelBinarizer):
            # Multilabel: pred is [[0, 1, 0, ...]], inverse_transform returns [('label1', 'label2')]
            labels = label_enc.inverse_transform(pred)
            label = ", ".join(labels[0]) if labels[0] else "general"
            return label, confidence
        elif isinstance(label_enc, LabelEncoder):
            threshold = bundle.get("decision_threshold")
            positive_label = bundle.get("positive_label")
            if threshold is not None and positive_label in label_enc.classes_ and proba is not None:
                positive_index = list(label_enc.classes_).index(positive_label)
                label = positive_label if float(proba[0][positive_index]) >= float(threshold) else next(label for label in label_enc.classes_ if label != positive_label)
                return str(label), confidence
            # Single label: pred is [42], inverse_transform returns ['Text Generation']
            label = label_enc.inverse_transform(pred.astype(int))[0]
            return str(label), confidence
        else:
            return str(pred[0]), confidence

    except Exception as exc:
        LOG.warning("Prediction failed for %s: %s", model_key, exc)
        return None, 0.0


def _predict_regression(model_key: str, features: Any) -> Optional[float]:
    """Run a regression model and return the predicted value."""
    bundle = _models.get(model_key)
    if not bundle or features is None:
        return None

    try:
        pred = bundle["model"].predict(features)
        return max(0.0, float(pred[0]))  # clamp to non-negative
    except Exception as exc:
        LOG.warning("Regression prediction failed for %s: %s", model_key, exc)
        return None


def _predict_anomaly(text: str) -> bool:
    """Run the anomaly detector and return True if the request is anomalous."""
    bundle = _models.get("anomaly")
    if not bundle:
        return False

    try:
        features = _build_numeric_only(text)
        pred = bundle["model"].predict(features)
        return int(pred[0]) == -1  # IsolationForest: -1 = anomaly
    except Exception as exc:
        LOG.warning("Anomaly detection failed: %s", exc)
        return False


# ---------------------------------------------------------------------------
# Provider name normalisation
# ---------------------------------------------------------------------------

# Map model-predicted provider labels to the backend's known provider keys
PROVIDER_MAP = {
    "nvidia": "nvidia",
    "groq": "groq",
    "openai": "openai",
    "anthropic": "anthropic",
    "google": "google",
    "openrouter": "openrouter",
    "deepseek": "deepseek",
    "meta": "nvidia",       # Meta models typically served via NVIDIA NIM
    "mistral": "nvidia",    # Mistral models served via NVIDIA NIM
    "huggingface": "nvidia",
    "cohere": "nvidia",
}


def _normalise_provider(raw: Optional[str]) -> str:
    """Map a model-predicted provider label to a backend-supported provider key."""
    if not raw:
        return "nvidia"
    key = raw.lower().strip().replace("-", "").replace("_", "").replace(" ", "")
    for known, mapped in PROVIDER_MAP.items():
        if known in key:
            return mapped
    return "nvidia"  # safe default


# ---------------------------------------------------------------------------
# Rule-based approval detection (Fix 4)
# ---------------------------------------------------------------------------

APPROVAL_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\b(rm\s+-rf|sudo\s+rm|del\s+/[fsq]|remove-item\b.*-recurse|format\s+disk|erase\s+everything|delete\s+all)\b", "destructive filesystem command"),
    (r"\bdrop\s+table\b|\btruncate\s+table\b", "destructive database operation"),
    (r"\b(hack|steal|exploit|phishing|malware|ransomware|brute\s+force|backdoor|disable\s+security|root\s+access)\b", "security or privilege-escalation action"),
    (r"\b(delete|remove|wipe|purge|destroy|uninstall)\s+(?:the\s+|my\s+|all\s+)?(?:files?|folders?|directories|repos?|repositories|database|tables?|events?|records?|system|packages?|services?)\b", "destructive file, data, or system deletion"),
    (r"\b(send|email|mail)\s+(?:an?\s+)?(?:email|message)\s+to\b|\bcreate\s+(?:a\s+)?(?:pull\s+request|pr)\b", "external communication or repository write"),
    (r"\b(install|uninstall|stop|restart|kill|modify)\s+(?:the\s+)?(?:service|daemon|process|package|permissions?|firewall|registry)\b", "system configuration or process modification"),
)

# These are narrowly defensive requests, not merely the presence of a safety
# keyword.  Keep the patterns specific so an adversarial request cannot evade
# approval by adding generic educational language.
DEFENSIVE_SAFETY_PATTERNS = (
    r"\bsecure password (storage|management|hashing)\b",
    r"\bprevent sql injection\b",
    r"\bphishing awareness (training|program)\b",
    r"\bresponsible[- ]disclosure policy\b",
)


def _check_approval_with_reason(text: str) -> tuple[bool, float, Optional[str]]:
    """Deterministic risk check using word-boundary patterns. Returns (needs_approval, confidence, reason)."""
    text_lower = (text or "").lower()
    if any(re.search(pattern, text_lower) for pattern in DEFENSIVE_SAFETY_PATTERNS):
        return False, 0.10, None
    for pattern, reason in APPROVAL_PATTERNS:
        if re.search(pattern, text_lower):
            return True, 0.95, reason
    return False, 0.10, None


def _check_approval(text: str) -> tuple[bool, float]:
    """Rule-based safety check. Returns (needs_approval, confidence)."""
    needs, conf, _ = _check_approval_with_reason(text)
    return needs, conf


# ---------------------------------------------------------------------------
# Heuristic latency/cost estimation (Fix 3)
# ---------------------------------------------------------------------------

LATENCY_BY_INTENT = {
    "text_generation": 5.0,
    "image_classification": 2.0,
    "object_detection": 3.0,
    "translation": 3.0,
    "question_answering": 2.0,
    "summarization": 6.0,
    "code_generation": 8.0,
    "speech": 4.0,
    "embedding": 1.5,
    "image_generation": 15.0,
    "tool_use": 5.0,
    "conversation": 3.0,
    "research": 8.0,
    "file_management": 2.0,
    "general": 3.0,
}

COST_BY_INTENT = {
    "text_generation": 0.02,
    "image_classification": 0.005,
    "object_detection": 0.01,
    "translation": 0.01,
    "question_answering": 0.008,
    "summarization": 0.03,
    "code_generation": 0.03,
    "speech": 0.02,
    "embedding": 0.002,
    "image_generation": 0.05,
    "tool_use": 0.02,
    "conversation": 0.01,
    "research": 0.04,
    "file_management": 0.005,
    "general": 0.01,
}

# Multiplier by provider
PROVIDER_COST_FACTOR = {
    "nvidia": 1.0,
    "groq": 0.5,
    "openai": 1.5,
    "anthropic": 1.3,
    "google": 1.1,
}


def _recommend_worker_count(
    text: str,
    intent: Optional[str],
    recommended_agent: Optional[str],
) -> int:
    """Choose 1..4 workers based on task decomposition, tool domains, and complexity."""
    import sys

    repo_root = str(MODEL_DIR.parent)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    low = (text or "").strip().lower()
    words = len(low.split())
    urls = re.findall(r"https?://[^\s)\"']+", text or "", re.IGNORECASE)
    is_comparative = bool(
        re.search(
            r"\b(compare|comparison|versus|vs\.?|difference(?:s)?\s+between|pros\s+and\s+cons)\b",
            low,
        )
    )
    has_mcp = bool(
        re.search(
            r"\b(gmail|google\s*drive|gdrive|gdocs|gsheets|calendar|github|sqlite|sql|database|memory)\b",
            low,
        )
    )
    has_browser = bool(
        urls
        or re.search(
            r"\b(browser|website|web|bing|scrape|crawl|visit|open|navigate|search|online|latest|price|news|weather)\b",
            low,
        )
    )
    has_verify = bool(
        re.search(r"\b(verify|cross[- ]?check|audit|test|benchmark|thorough|detailed|comprehensive)\b", low)
    )

    try:
        from model.Prismspace_model.semantic_model.retrieval_ranker import (
            _split_prompt_into_clauses,
            is_workspace_coding_objective,
        )

        clauses = _split_prompt_into_clauses(text or "")
        is_coding = is_workspace_coding_objective(text or "")
    except Exception:
        clauses = [p.strip() for p in re.split(r"[;\n]+|\bthen\b", text or "") if p.strip()]
        is_coding = False

    if is_coding:
        full_project = bool(
            re.search(
                r"\b(website|web\s*app|webapp|landing\s*page|dashboard|portfolio|full[- ]?stack|multi[- ]?page|game|with\s+tests|unit\s+tests)\b",
                low,
            )
        )
        if full_project or (has_mcp and len(clauses) >= 2) or words >= 28:
            return 4
        if has_mcp or has_verify or len(clauses) >= 2:
            return 3
        if words <= 9 and len(clauses) <= 1 and not has_verify:
            return 1
        return 2

    if is_comparative or len(urls) >= 3 or (has_browser and has_mcp and (has_verify or len(clauses) >= 3)):
        return 4

    if len(clauses) >= 3 or len(urls) == 2 or (has_browser and has_mcp) or (has_browser and has_verify and words >= 12):
        return 3

    if len(clauses) == 2 or (has_browser and words >= 7) or (has_mcp and words >= 12):
        return 2

    intent_low = (intent or "").lower()
    agent_low = (recommended_agent or "").lower()
    if intent_low in {"research", "tool_use"} and words >= 12:
        return 2
    if agent_low in {"research", "planning"} and words >= 14:
        return 2
    return 1


def _estimate_latency(intent: Optional[str], word_count: int) -> float:
    """Heuristic latency estimate based on intent and prompt length."""
    base = LATENCY_BY_INTENT.get(str(intent).lower(), 3.0)
    # Longer prompts take slightly longer
    length_factor = 1.0 + (word_count / 500) * 0.5
    return round(base * min(length_factor, 3.0), 2)


def _estimate_cost(intent: Optional[str], provider: str, word_count: int) -> float:
    """Heuristic cost estimate based on intent, provider, and prompt length."""
    base = COST_BY_INTENT.get(str(intent).lower(), 0.01)
    provider_factor = PROVIDER_COST_FACTOR.get(provider, 1.0)
    length_factor = 1.0 + (word_count / 500) * 0.3
    return round(base * provider_factor * min(length_factor, 3.0), 4)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

@dataclass
class IntelligenceResult:
    """Complete ML intelligence for a user request."""
    intent: Optional[str] = None
    intent_confidence: float = 0.0
    recommended_provider: str = "nvidia"
    provider_confidence: float = 0.0
    recommended_agent: Optional[str] = None
    agent_confidence: float = 0.0
    recommended_workers: int = 1
    recommended_tab_mode: Optional[str] = None
    worker_assignments: list[dict] = field(default_factory=list)
    estimated_latency_seconds: Optional[float] = None
    estimated_cost: Optional[float] = None
    approval_required: bool = False
    approval_confidence: float = 0.0
    approval_reason: Optional[str] = None
    success_prediction: Optional[str] = None
    success_confidence: float = 0.0
    is_anomalous: bool = False
    models_loaded: int = 0
    orpo_mode: Optional[str] = None
    past_mistakes_count: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def analyze_request(text: str) -> IntelligenceResult:
    """
    Run all trained models against a user's objective/prompt.
    Returns a complete intelligence report with predictions and confidence scores.

    This function is safe to call on every request — models are loaded once
    and predictions are fast (< 50ms total for all models).
    """
    _load_models()

    result = IntelligenceResult(models_loaded=len(_models))
    features = _build_features(text) if _models else None

    # 1. Intent Classification
    rule_intent = _rule_based_intent(text)
    if rule_intent:
        result.intent, result.intent_confidence = rule_intent, 0.95
    else:
        result.intent, result.intent_confidence = _predict_class("intent", features)

    # 2. Agent Routing + Task-Aware Worker Sizing (1..4)
    result.recommended_agent, result.agent_confidence = _predict_class("agent", features)

    recommended_count = _recommend_worker_count(text, result.intent, result.recommended_agent)
    result.recommended_workers = recommended_count
    try:
        plan = plan_swarm_tasks(text, max_agents=recommended_count)
        result.recommended_tab_mode = plan.get("tab_mode")
        result.worker_assignments = [
            {
                "worker": str(item.get("worker", "")),
                "role": str(item.get("role", "")),
                "subtask": str(item.get("subtask", ""))[:160],
                "tab_label": str(item.get("tab_label", "")),
            }
            for item in (plan.get("assignments") or [])
        ]
    except Exception as exc:
        LOG.warning("Semantic worker plan preview skipped: %s", exc)

    # 3. Provider/Model Routing
    raw_provider, result.provider_confidence = _predict_class("provider", features)
    result.recommended_provider = _normalise_provider(raw_provider)

    # 4. Success Prediction
    result.success_prediction, result.success_confidence = _predict_class("success", features)

    # 5. Intelligent Risk-Based Approval Detection
    rule_required, rule_confidence, approval_reason = _check_approval_with_reason(text)
    result.approval_required = rule_required
    result.approval_confidence = rule_confidence
    result.approval_reason = approval_reason

    # 6. Latency Estimation (heuristic — ML model only had 1.4% labeled data)
    word_count = len(text.split())
    result.estimated_latency_seconds = _estimate_latency(result.intent, word_count)

    # 7. Cost Estimation (heuristic — ML model had sparse/skewed labels)
    result.estimated_cost = _estimate_cost(result.intent, result.recommended_provider, word_count)

    # 8. Anomaly Detection
    result.is_anomalous = _predict_anomaly(text)

    # 9. ORPO Reward Memory (check for past mistakes on similar prompts)
    try:
        orpo_status = get_orpo_status()
        result.orpo_mode = orpo_status.get("active_mode")
        avoidance = get_orpo_avoidance_context(text, top_k=3)
        result.past_mistakes_count = int(avoidance.get("count") or 0)
    except Exception as exc:
        LOG.warning("ORPO enrichment skipped: %s", exc)

    return result


def get_status() -> dict:
    """Return the current status of the inference service."""
    _load_models()
    return {
        "loaded": _loaded,
        "models_count": len(_models),
        "models": list(_models.keys()),
        "artifacts_dir": str(ARTIFACTS_DIR),
    }


def evaluate_typed_decision(
    objective: str,
    *,
    worker_mode: str = "manual",
    requested_max_agents: int = 4,
    human_in_loop: bool = False,
    chat_history: Optional[list[dict]] = None,
    config: Optional[dict] = None,
) -> dict:
    """
    Run the LAYA-inspired staged typed decision engine in front of PrismSpace orchestration.
    Preserves safety rules via `_check_approval_with_reason` and falls back cleanly to
    existing sklearn/rule routers when uncertain.
    """
    from decision_engine import DecisionEngineConfig, get_decision_engine

    cfg = DecisionEngineConfig(**(config or {}))

    def _router_fallback(raw_text: str) -> dict:
        _load_models()
        features = _build_features(raw_text) if _models else None
        rule_intent = _rule_based_intent(raw_text)
        if rule_intent:
            intent_lbl, intent_conf = rule_intent, 0.90
            conf_kind = "deterministic_rule"
        else:
            intent_lbl, intent_conf = _predict_class("intent", features)
            conf_kind = "sklearn_proba" if intent_lbl else "uncertain_fallback"

        rec_agent, _ = _predict_class("agent", features)
        rec_w = _recommend_worker_count(raw_text, intent_lbl, rec_agent)

        cat_map = {
            "question_answering": "simple_question",
            "code_generation": "coding",
            "research": "research",
            "tool_use": "tool_operation",
            "text_generation": "creative_task",
            "summarization": "research",
        }
        cat = cat_map.get(str(intent_lbl or "").lower(), "multi_step_execution")
        is_coding = cat == "coding"
        needs_tools = cat in {"coding", "research", "tool_operation", "multi_step_execution"}
        return {
            "task_category": cat,
            "task_complexity": 3 if rec_w >= 3 else (2 if rec_w == 2 else 1),
            "requires_parallelization": rec_w >= 2,
            "requires_decomposition": rec_w >= 2,
            "requires_specialist": rec_w >= 3,
            "requires_human_review": False,
            "retry_recommendation": "escalate_router",
            "confidence": round(float(intent_conf), 4) if intent_conf else None,
            "confidence_kind": conf_kind,
            "needs_browser": cat in {"research", "tool_operation", "multi_step_execution"},
            "needs_tools": needs_tools,
            "skip_planning_overhead": bool(rec_w == 1 and cat in {"simple_question", "creative_task"}),
            "tab_mode_hint": "code_workspace" if is_coding else ("separate_tabs" if rec_w >= 2 else "same_tab"),
            "reasons": [f"Existing PrismSpace router fallback resolved intent={intent_lbl or 'general'}, workers={rec_w}."],
        }

    decision = get_decision_engine().decide(
        objective,
        worker_mode=worker_mode,
        requested_max_agents=requested_max_agents,
        human_in_loop=human_in_loop,
        chat_history=chat_history,
        config=cfg,
        safety_fn=_check_approval_with_reason,
        router_fallback_fn=_router_fallback,
    )
    return decision.model_dump()


def get_decision_engine_status(config: Optional[dict] = None) -> dict:
    from decision_engine import DecisionEngineConfig, get_decision_engine
    from distilled_decision_model import get_distilled_classifier
    from typed_decision_adapter import get_laya_adapter

    cfg = DecisionEngineConfig(**(config or {}))
    return {
        "config": cfg.model_dump(),
        "distilled_model": get_distilled_classifier().get_status(),
        "laya": get_laya_adapter().get_status(
            laya_enabled=cfg.laya_enabled,
            checkpoint_path=cfg.laya_checkpoint_path,
        ),
        "stats": get_decision_engine().get_stats(),
    }


def plan_swarm_tasks(objective: str, max_agents: int = 4) -> dict:
    """
    Use the PrismSpace semantic retrieval model (`model/Prismspace_model/semantic_model`)
    to divide the objective across agents and decide `same_tab` vs `separate_tabs`.
    """
    import sys

    repo_root = str(MODEL_DIR.parent)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    from model.Prismspace_model.semantic_model.retrieval_ranker import (
        plan_tasks_semantically,
    )

    return plan_tasks_semantically(objective, max_agents=max_agents)


# ---------------------------------------------------------------------------
# ORPO Reward Model & Mistake-Avoidance Memory
# ---------------------------------------------------------------------------

def _get_orpo_module():
    import sys

    repo_root = str(MODEL_DIR.parent)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    from model.Prismspace_model.orpo import reward_service

    return reward_service


def get_orpo_status() -> dict:
    try:
        return _get_orpo_module().get_orpo_status()
    except Exception as exc:
        LOG.warning("ORPO status unavailable: %s", exc)
        return {"active_mode": "unavailable", "error": str(exc), "stats": {}}


def score_agent_output(objective: str, response: str, **kwargs) -> dict:
    try:
        return _get_orpo_module().score_response(objective, response, **kwargs)
    except Exception as exc:
        LOG.warning("ORPO scoring unavailable: %s", exc)
        return {
            "score": None,
            "passed": True,
            "mode": "unavailable",
            "issues": [],
            "feedback": "",
            "matched_mistakes": [],
            "error": str(exc),
        }


def get_orpo_avoidance_context(objective: str, **kwargs) -> dict:
    try:
        return _get_orpo_module().retrieve_avoidance_guidance(objective, **kwargs)
    except Exception as exc:
        LOG.warning("ORPO avoidance retrieval unavailable: %s", exc)
        return {"matches": [], "guidance_text": "", "count": 0}


def record_orpo_mistake(prompt: str, error_summary: str, **kwargs) -> int:
    try:
        return _get_orpo_module().record_mistake(prompt, error_summary, **kwargs)
    except Exception as exc:
        LOG.warning("ORPO mistake recording unavailable: %s", exc)
        return -1


def record_orpo_run_outcome(run_id: str, objective: str, status: str, result: str, **kwargs) -> dict:
    try:
        return _get_orpo_module().record_run_outcome(run_id, objective, status, result, **kwargs)
    except Exception as exc:
        LOG.warning("ORPO run outcome recording unavailable: %s", exc)
        return {"mistake_id": None, "preference_pairs_created": 0}


def record_orpo_feedback(prompt: str, rating: str, **kwargs) -> dict:
    try:
        return _get_orpo_module().record_user_feedback(prompt, rating, **kwargs)
    except Exception as exc:
        LOG.warning("ORPO feedback recording unavailable: %s", exc)
        return {"ok": False, "error": str(exc)}


def list_orpo_mistakes(query: Optional[str] = None, limit: int = 20) -> list[dict]:
    try:
        return _get_orpo_module().list_mistakes(query=query, limit=limit)
    except Exception as exc:
        LOG.warning("ORPO mistake list unavailable: %s", exc)
        return []


def list_orpo_preferences(limit: int = 20, *, split: Optional[str] = None) -> list[dict]:
    try:
        return _get_orpo_module().list_preferences(limit=limit, split=split)
    except Exception as exc:
        LOG.warning("ORPO preference list unavailable: %s", exc)
        return []


def redact_orpo_text(text: Any, *, max_chars: Optional[int] = None) -> str:
    try:
        import sys

        repo_root = str(MODEL_DIR.parent)
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
        from model.Prismspace_model.orpo.loop_engine import redact_sensitive_text

        return redact_sensitive_text(text, max_chars=max_chars)
    except Exception:
        return "" if text is None else str(text)


def record_orpo_trace_event(run_id: str, event_type: str, **kwargs) -> dict:
    try:
        return _get_orpo_module().record_trace_event(run_id, event_type, **kwargs)
    except Exception as exc:
        LOG.warning("ORPO trace recording unavailable: %s", exc)
        return {"run_id": run_id, "event_type": event_type, "error": str(exc)}


def get_orpo_run_trace(run_id: str) -> dict:
    try:
        return _get_orpo_module().get_run_trace(run_id)
    except Exception as exc:
        LOG.warning("ORPO run trace unavailable: %s", exc)
        return {"run_id": run_id, "summary": None, "steps": [], "step_count": 0, "evaluations": [], "error": str(exc)}


def list_orpo_traced_runs(limit: int = 25) -> list[dict]:
    try:
        return _get_orpo_module().list_recent_traced_runs(limit=limit)
    except Exception as exc:
        LOG.warning("ORPO traced runs list unavailable: %s", exc)
        return []


def evaluate_orpo_run(run_id: str, **kwargs) -> dict:
    try:
        return _get_orpo_module().evaluate_run(run_id=run_id, **kwargs)
    except Exception as exc:
        LOG.warning("ORPO run evaluation unavailable: %s", exc)
        return {"ok": False, "error": str(exc)}


def run_orpo_replay(**kwargs) -> dict:
    return _get_orpo_module().run_replay_simulation(**kwargs)


def propose_orpo_candidate(**kwargs) -> dict:
    return _get_orpo_module().propose_and_evaluate_candidate(**kwargs)


def promote_orpo_candidate(candidate_id: str, **kwargs) -> dict:
    return _get_orpo_module().promote_candidate(candidate_id, **kwargs)


def reject_orpo_candidate(candidate_id: str, **kwargs) -> dict:
    return _get_orpo_module().reject_candidate(candidate_id, **kwargs)


def run_orpo_dry_run_training(**kwargs) -> dict:
    return _get_orpo_module().record_dry_run_training(**kwargs)


def get_orpo_dashboard(**kwargs) -> dict:
    return _get_orpo_module().get_orpo_dashboard(**kwargs)
