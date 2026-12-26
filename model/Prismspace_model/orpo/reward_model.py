# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from pathlib import Path
from typing import Any

from ...training.trainer import TabularTrainer, TrainResult
from .loop_engine import probe_training_capabilities, validate_orpo_dataset_splits


class RewardModel(TabularTrainer):
    """Pairwise preference trainer wrapper with honest capability & dataset validation."""

    def __init__(self, output_dir: str | Path, seed: int = 42) -> None:
        super().__init__("reward", "classification", output_dir, seed)

    def fit_preferences(self, frame: Any) -> TrainResult:
        chosen = next((c for c in frame if str(c).lower() in {"_chosen", "chosen", "accepted", "preferred"}), None)
        rejected = next((c for c in frame if str(c).lower() in {"_rejected", "rejected", "dispreferred"}), None)
        prompt = next((c for c in frame if str(c).lower() in {"prompt", "objective", "_prompt"}), None)
        if not chosen or not rejected:
            return TrainResult("reward", False, "No chosen/rejected preference pairs; ORPO training skipped")

        rows = frame.to_dict(orient="records") if hasattr(frame, "to_dict") else list(frame)
        normalized = [
            {
                "prompt": str(r.get(prompt or "prompt") or ""),
                "chosen": str(r.get(chosen) or ""),
                "rejected": str(r.get(rejected) or ""),
                "comparison_basis": str(r.get("comparison_basis") or "curated_import"),
            }
            for r in rows
        ]
        validation = validate_orpo_dataset_splits(normalized, [], min_train_rows=2)
        if not validation["valid"]:
            return TrainResult(
                "reward",
                False,
                "Invalid or insufficient preference pairs: " + "; ".join(validation["errors"]),
                metrics={"valid_pairs": len(normalized)},
            )

        caps = probe_training_capabilities(Path(__file__).resolve().parent / "artifacts")
        if not caps["live_training_ready"]:
            return TrainResult(
                "reward",
                False,
                "Validated preference pairs; run train_reward_orpo.py on a CUDA GPU host with a licensed base model.",
                metrics={"validated_pairs": len(normalized), **caps},
            )
        return TrainResult(
            "reward",
            False,
            "Use model/Prismspace_model/orpo/train_reward_orpo.py --preferences-dir <dir> to build an isolated candidate adapter.",
            metrics={"validated_pairs": len(normalized), **caps},
        )
