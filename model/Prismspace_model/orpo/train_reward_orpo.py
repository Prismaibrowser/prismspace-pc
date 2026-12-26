# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""Fine-tune a local causal language model on validated preference splits with ORPO.

Supports both curated split directories (`--preferences-dir` containing
``train.jsonl``, ``validation.jsonl``, optional ``holdout.jsonl`` and
``split_manifest.json``) and explicit `--train-file` / `--eval-file` paths, as
well as `--export-runtime-splits` to snapshot validated SQLite runtime
preferences into leakage-free splits before running.

``--dry-run`` runs strictly on CPU without downloading models or requiring CUDA:
it validates schema, minimum pair count, zero prompt leakage across splits, and
writes an inspectable candidate manifest + evaluation report without overwriting
existing active adapters.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Reduce CUDA memory fragmentation — must be set before torch is imported
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

try:
    from .loop_engine import (
        probe_training_capabilities,
        validate_orpo_dataset_splits,
    )
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from model.Prismspace_model.orpo.loop_engine import (
        probe_training_capabilities,
        validate_orpo_dataset_splits,
    )

ACTIVE_ARTIFACTS_DIR = (Path(__file__).resolve().parent / "artifacts").resolve()


def _read_jsonl_rows(path: Path, *, max_samples: int = 0) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Preference dataset file not found: {path}")
    rows: list[dict[str, Any]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_no} contains malformed JSON: {exc}") from exc
        if not isinstance(obj, dict):
            raise ValueError(f"{path}:{line_no} must be a JSON object")
        rows.append(obj)
        if max_samples and len(rows) >= max_samples:
            break
    return rows


def _load_hf_pairs(path: Path, cache_dir: Path, max_samples: int = 0):
    from datasets import load_dataset

    dataset = load_dataset("json", data_files=str(path), split="train", cache_dir=str(cache_dir))
    required = {"prompt", "chosen", "rejected"}
    missing = required - set(dataset.column_names)
    if missing:
        raise ValueError(f"{path} is missing preference columns: {sorted(missing)}")
    dataset = dataset.filter(lambda row: all(isinstance(row[key], str) and row[key].strip() for key in required))
    if not len(dataset):
        raise ValueError(f"{path} contains no usable preference pairs")
    dataset = dataset.select_columns(["prompt", "chosen", "rejected"])
    if max_samples:
        dataset = dataset.select(range(min(max_samples, len(dataset))))
    return dataset


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-path", default="model/datasets/training/Qwen2.5-1.5B")
    parser.add_argument("--preferences-dir", default="",
                        help="Directory containing validated train.jsonl, validation.jsonl, holdout.jsonl, and split_manifest.json")
    parser.add_argument("--export-runtime-splits", action="store_true",
                        help="Export current validated runtime preferences into candidate dataset_splits/ before validation/training")
    parser.add_argument("--train-file", default="model/datasets/training/curated/reward/train.jsonl")
    parser.add_argument("--eval-file", default="model/datasets/testing/curated/reward/test.jsonl")
    parser.add_argument("--holdout-file", default="")
    parser.add_argument("--output-dir", default="",
                        help="Candidate output directory (defaults to model/Prismspace_model/orpo/candidates/cand-<id> so live artifacts are never overwritten)")
    parser.add_argument("--allow-overwrite-active", action="store_true",
                        help="Explicit opt-in required if output-dir resolves to active artifacts directory")
    parser.add_argument("--merge-output", default="",
                        help="Optional standalone model directory after merging the ORPO adapter")
    parser.add_argument("--cache-dir", default="model/artifacts/huggingface_cache")
    parser.add_argument("--min-train-rows", type=int, default=2,
                        help="Minimum validated training pairs required before dry-run/training can proceed")
    parser.add_argument("--max-length", type=int, default=256)
    parser.add_argument("--epochs", type=float, default=2.0)
    parser.add_argument("--learning-rate", type=float, default=8e-6)
    parser.add_argument("--beta", type=float, default=0.1)
    parser.add_argument("--max-train-samples", type=int, default=0)
    parser.add_argument("--max-eval-samples", type=int, default=500)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--lora-rank", type=int, default=8)
    parser.add_argument("--dataloader-workers", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    candidate_version = f"orpo-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
    default_out = Path(__file__).resolve().parent / "candidates" / candidate_version
    output_dir = Path(args.output_dir) if args.output_dir else default_out
    if output_dir.resolve() == ACTIVE_ARTIFACTS_DIR and not args.allow_overwrite_active:
        raise PermissionError(
            f"Refusing to overwrite active adapter directory {ACTIVE_ARTIFACTS_DIR} directly. "
            "Write to a candidate directory and promote only after replay/evaluation & human approval."
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    split_manifest: dict[str, Any] = {}

    if args.export_runtime_splits:
        from model.Prismspace_model.orpo.reward_service import get_orpo_service

        split_dir = output_dir / "dataset_splits"
        split_manifest = get_orpo_service().export_split_datasets(
            split_dir,
            min_train_rows=args.min_train_rows,
        )
        train_path = split_dir / "train.jsonl"
        eval_path = split_dir / "validation.jsonl"
        holdout_path: Path | None = split_dir / "holdout.jsonl"
    elif args.preferences_dir:
        pref_dir = Path(args.preferences_dir)
        train_path = pref_dir / "train.jsonl"
        eval_path = pref_dir / "validation.jsonl"
        holdout_cand = pref_dir / "holdout.jsonl"
        holdout_path = holdout_cand if holdout_cand.is_file() else None
        manifest_file = pref_dir / "split_manifest.json"
        if manifest_file.is_file():
            split_manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    else:
        train_path = Path(args.train_file)
        eval_path = Path(args.eval_file)
        holdout_path = Path(args.holdout_file) if args.holdout_file else None

    train_rows = _read_jsonl_rows(train_path, max_samples=args.max_train_samples)
    eval_rows = _read_jsonl_rows(eval_path, max_samples=args.max_eval_samples) if eval_path.is_file() else []
    holdout_rows = _read_jsonl_rows(holdout_path) if (holdout_path and holdout_path.is_file()) else []

    validation = validate_orpo_dataset_splits(
        train_rows,
        eval_rows,
        holdout_rows=holdout_rows,
        min_train_rows=args.min_train_rows,
    )
    if not validation["valid"]:
        raise ValueError("ORPO dataset validation failed: " + "; ".join(validation["errors"]))

    model_path = Path(args.model_path)
    cache_dir = Path(args.cache_dir)
    caps = probe_training_capabilities(ACTIVE_ARTIFACTS_DIR)
    manifest_digest = hashlib.sha256(
        json.dumps(
            {"train": len(train_rows), "eval": len(eval_rows), "holdout": len(holdout_rows), "train_file": str(train_path)},
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:16]

    manifest = {
        "candidate_version": candidate_version,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "base_model": str(model_path),
        "base_model_present_locally": model_path.exists(),
        "train_file": str(train_path),
        "eval_file": str(eval_path),
        "holdout_file": str(holdout_path) if holdout_path else None,
        "data_manifest_hash": manifest_digest,
        "split_manifest": split_manifest or validation,
        "validation": validation,
        "training_parameters": {
            "max_length": args.max_length,
            "epochs": args.epochs,
            "learning_rate": args.learning_rate,
            "beta": args.beta,
            "lora_rank": args.lora_rank,
            "effective_batch_size": args.batch_size * args.grad_accum,
        },
        "artifact_dir": str(output_dir),
        "capabilities": caps,
        "promotion_decision": "pending_evaluation_and_human_approval",
    }
    (output_dir / "training_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if args.dry_run:
        eval_report = {
            **manifest,
            "mode": "dry_run",
            "live_training_executed": False,
            "evaluation": None,
        }
        (output_dir / "evaluation_report.json").write_text(json.dumps(eval_report, indent=2), encoding="utf-8")
        print(json.dumps(eval_report, indent=2))
        return 0

    if not model_path.exists():
        raise FileNotFoundError(
            f"Base model directory does not exist for live ORPO training: {model_path}. "
            "Supply --model-path pointing to a local licensed base model or run with --dry-run."
        )
    if not caps["cuda_available"]:
        raise RuntimeError("Live ORPO training requires CUDA. Run on a dedicated CUDA GPU host; CPU fallback is disabled for training.")
    if not eval_rows:
        raise ValueError("Live ORPO training requires a non-empty validation split (validation.jsonl).")

    import torch
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl.experimental.orpo import ORPOConfig, ORPOTrainer

    cache_dir.mkdir(parents=True, exist_ok=True)
    train_dataset = _load_hf_pairs(train_path, cache_dir, args.max_train_samples)
    eval_dataset = _load_hf_pairs(eval_path, cache_dir, args.max_eval_samples)

    tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
    tokenizer.pad_token = tokenizer.pad_token or tokenizer.eos_token

    # fp16 avoids the NaN-prone bf16 ORPO path on some consumer GPUs.
    model = AutoModelForCausalLM.from_pretrained(
        model_path, local_files_only=True, torch_dtype=torch.float16, device_map="auto"
    )
    model.config.use_cache = False

    peft_config = LoraConfig(
        r=args.lora_rank,
        lora_alpha=args.lora_rank * 2,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
    )

    config = ORPOConfig(
        output_dir=str(output_dir),
        learning_rate=args.learning_rate,
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        gradient_checkpointing=True,
        fp16=True,
        bf16=False,
        max_grad_norm=1.0,
        dataloader_num_workers=args.dataloader_workers,
        dataloader_pin_memory=False,
        logging_steps=10,
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=1,
        report_to="none",
        max_length=args.max_length,
        beta=args.beta,
        seed=42,
    )

    trainer = ORPOTrainer(
        model=model,
        args=config,
        train_dataset=train_dataset,
        eval_dataset=eval_dataset,
        processing_class=tokenizer,
        peft_config=peft_config,
    )
    trainer.train()
    evaluation = {key: float(value) for key, value in trainer.evaluate().items() if isinstance(value, (int, float))}
    trainer.save_model(str(output_dir))
    tokenizer.save_pretrained(output_dir)
    if args.merge_output:
        from peft import PeftModel

        merge_base = AutoModelForCausalLM.from_pretrained(
            model_path, local_files_only=True, torch_dtype=torch.float16
        )
        merged = PeftModel.from_pretrained(merge_base, str(output_dir)).merge_and_unload()
        merged.save_pretrained(args.merge_output, safe_serialization=True)
        tokenizer.save_pretrained(args.merge_output)

    report = {
        **manifest,
        "mode": "live_cuda",
        "live_training_executed": True,
        "evaluation": evaluation,
        "merge_output": args.merge_output,
        "promotion_decision": "awaiting_replay_gate_and_human_approval",
    }
    (output_dir / "evaluation_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
