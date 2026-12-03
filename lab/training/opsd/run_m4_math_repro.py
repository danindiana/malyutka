#!/usr/bin/env python3
"""M4 Reduced-Budget GPU OPSD Math Reproduction on Qwen/Qwen3-1.7B (Zhao et al., ICML 2026).

Compares Base vs SFT (reference solutions) vs OPSD (exact full-vocabulary forward KL
with pointwise f-divergence clipping + physically separate frozen initial teacher) on
a strictly disjoint HuggingFaceH4/MATH-500 (Levels 3-5) train/val/held-out split.

Explicitly labeled as a reduced-budget local reproduction (enable_thinking=False,
max_new_tokens=512, LoRA r=16 on 24 train / 8 val / 24 held-out test problems), NOT
a full-budget replication of Zhao et al. Table 2 (AIME24/AIME25/HMMT25 at 16k tokens).
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import pathlib
import random
import sys
import time
from typing import Any

# Ensure lab/ is importable
LAB_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(LAB_ROOT) not in sys.path:
    sys.path.insert(0, str(LAB_ROOT))

import torch
import torch.nn.functional as F
from datasets import load_dataset
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

from evaluation.holdout import assert_split_disjointness
from evaluation.stats import (
    cluster_bootstrap_ci,
    paired_permutation_test,
    task_level_paired_differences,
)
from training.opsd.objective import FrozenTeacherGuard, build_opsd_prompts
from training.opsd.torch_trainer import (
    digest_torch_module,
    extract_boxed_answer,
    math_answers_match,
    torch_opsd_forward_kl_loss,
)

MODEL_ID = "Qwen/Qwen3-1.7B"
MODEL_REV = "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e"
SYSTEM_MSG = (
    "You are a careful mathematical problem solver. Solve the problem step by step "
    "and put your final answer inside \\boxed{...}."
)


def format_chat(tokenizer: Any, user_text: str) -> str:
    msgs = [
        {"role": "system", "content": SYSTEM_MSG},
        {"role": "user", "content": user_text},
    ]
    return tokenizer.apply_chat_template(
        msgs,
        tokenize=False,
        add_generation_prompt=True,
        enable_thinking=False,
    )


def build_disjoint_splits(
    seed: int = 20261202,
    n_train: int = 24,
    n_val: int = 8,
    n_test: int = 24,
) -> dict[str, list[dict[str, Any]]]:
    ds = load_dataset("HuggingFaceH4/MATH-500", split="test")
    # Select Levels 3-5 so Qwen3-1.7B is non-trivial / below ceiling.
    rows = [dict(r) for r in ds if int(r["level"]) in (3, 4, 5)]
    rng = random.Random(seed)
    rng.shuffle(rows)
    need = n_train + n_val + n_test
    if len(rows) < need:
        raise ValueError(f"need {need} rows, only found {len(rows)}")
    train = rows[:n_train]
    val = rows[n_train : n_train + n_val]
    test = rows[n_train + n_val : need]
    assert_split_disjointness(
        {r["unique_id"] for r in train},
        {r["unique_id"] for r in val},
        {r["unique_id"] for r in test},
    )
    return {"train": train, "val": val, "held_out_test": test}


@torch.no_grad()
def evaluate_arm(
    model: Any,
    tokenizer: Any,
    rows: list[dict[str, Any]],
    device: str,
    max_new_tokens: int = 512,
    batch_size: int = 8,
) -> dict[str, Any]:
    """Strictly teacher-free deterministic evaluation (greedy decoding)."""
    model.eval()
    prev_padding = tokenizer.padding_side
    tokenizer.padding_side = "left"
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    t0 = time.monotonic()
    total_prompt_tokens = 0
    total_gen_tokens = 0
    per_item: list[dict[str, Any]] = []

    for start in range(0, len(rows), batch_size):
        batch = rows[start : start + batch_size]
        prompts = []
        for r in batch:
            p = build_opsd_prompts(r["problem"], r["solution"])["student_prompt"]
            if r["solution"] in p:
                raise RuntimeError("privileged reference solution leaked into eval prompt")
            prompts.append(format_chat(tokenizer, p))
        enc = tokenizer(prompts, return_tensors="pt", padding=True).to(device)
        prompt_len = enc["input_ids"].shape[1]
        total_prompt_tokens += int(enc["attention_mask"].sum().item())

        out_ids = model.generate(
            **enc,
            max_new_tokens=max_new_tokens,
            do_sample=False,
            pad_token_id=tokenizer.pad_token_id,
        )
        for i, r in enumerate(batch):
            gen = out_ids[i, prompt_len:]
            # Trim trailing pad/eos
            eos_positions = (gen == tokenizer.eos_token_id).nonzero(as_tuple=False)
            if eos_positions.numel() > 0:
                gen = gen[: int(eos_positions[0].item()) + 1]
            n_gen = int(gen.numel())
            total_gen_tokens += n_gen
            text = tokenizer.decode(gen, skip_special_tokens=True)
            pred = extract_boxed_answer(text)
            ok = math_answers_match(pred, r["answer"])
            per_item.append({
                "task": r["unique_id"],
                "level": int(r["level"]),
                "subject": r["subject"],
                "gold": r["answer"],
                "pred": pred,
                "operational_pass": bool(ok),
                "generated_tokens": n_gen,
                "truncated_at_budget": n_gen >= max_new_tokens and (eos_positions.numel() == 0),
            })

    tokenizer.padding_side = prev_padding
    wall = time.monotonic() - t0
    passed = sum(1 for x in per_item if x["operational_pass"])
    truncated = sum(1 for x in per_item if x["truncated_at_budget"])
    return {
        "n_problems": len(rows),
        "passed": passed,
        "accuracy": passed / len(rows) if rows else 0.0,
        "truncated_count": truncated,
        "prompt_tokens": total_prompt_tokens,
        "generated_tokens": total_gen_tokens,
        "mean_generated_tokens": total_gen_tokens / len(rows) if rows else 0.0,
        "wall_seconds": round(wall, 3),
        "items": per_item,
    }


def make_lora_student(base_model_path: str, device: str) -> Any:
    base = AutoModelForCausalLM.from_pretrained(
        base_model_path,
        dtype=torch.bfloat16,
    ).to(device)
    cfg = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.0,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(base, cfg)
    model.config.use_cache = False
    return model


def train_sft(
    base_model_path: str,
    tokenizer: Any,
    train_rows: list[dict[str, Any]],
    device: str,
    epochs: int = 2,
    lr: float = 5e-5,
    max_seq_tokens: int = 1536,
    grad_accum: int = 8,
) -> tuple[Any, dict[str, Any]]:
    """Arm D: Standard assistant-masked SFT on reference solutions y*."""
    torch.manual_seed(42)
    model = make_lora_student(base_model_path, device)
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=lr)
    torch.cuda.reset_peak_memory_stats(device)
    t0 = time.monotonic()

    losses: list[float] = []
    opt_steps = 0
    eligible_tokens_total = 0
    total_seq_tokens = 0

    model.train()
    for ep in range(epochs):
        for b_start in range(0, len(train_rows), max(1, grad_accum)):
            batch = train_rows[b_start : b_start + max(1, grad_accum)]
            opt.zero_grad(set_to_none=True)
            batch_losses: list[float] = []
            valid_items = []
            for r in batch:
                p_text = format_chat(tokenizer, build_opsd_prompts(r["problem"], r["solution"])["student_prompt"])
                p_ids = tokenizer(p_text, add_special_tokens=False)["input_ids"]
                sol_text = r["solution"].strip() + tokenizer.eos_token
                s_ids = tokenizer(sol_text, add_special_tokens=False)["input_ids"]
                full_ids = (p_ids + s_ids)[:max_seq_tokens]
                prompt_len = min(len(p_ids), len(full_ids) - 1)
                if len(full_ids) > prompt_len + 1:
                    valid_items.append((full_ids, prompt_len))
            if not valid_items:
                continue
            denom = float(len(valid_items))
            for full_ids, prompt_len in valid_items:
                input_ids = torch.tensor([full_ids], dtype=torch.long, device=device)
                labels = input_ids.clone()
                labels[:, :prompt_len] = -100
                elig = int((labels[:, 1:] != -100).sum().item())

                out = model(input_ids=input_ids, labels=labels)
                loss = out.loss
                if not torch.isfinite(loss):
                    raise RuntimeError("non-finite SFT loss")
                (loss / denom).backward()
                batch_losses.append(float(loss.item()))
                eligible_tokens_total += elig
                total_seq_tokens += len(full_ids)

            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            opt_steps += 1
            losses.extend(batch_losses)

    wall = time.monotonic() - t0
    peak_gb = torch.cuda.max_memory_allocated(device) / (1024 ** 3)
    n_params = sum(p.numel() for p in model.parameters())
    model.config.use_cache = True
    return model, {
        "arm": "D_SFT",
        "trajectories": len(losses),
        "optimizer_steps": opt_steps,
        "batch_size": grad_accum,
        "epochs": epochs,
        "lr": lr,
        "initial_loss": round(losses[0], 4) if losses else None,
        "final_loss": round(losses[-1], 4) if losses else None,
        "mean_loss": round(sum(losses) / len(losses), 4) if losses else None,
        "eligible_loss_tokens": eligible_tokens_total,
        "total_forward_tokens": total_seq_tokens,
        "approx_train_flops": int(6 * n_params * total_seq_tokens),
        "wall_seconds": round(wall, 3),
        "peak_vram_gb_student": round(peak_gb, 3),
    }


def train_opsd(
    base_model_path: str,
    tokenizer: Any,
    train_rows: list[dict[str, Any]],
    student_device: str,
    teacher_device: str,
    epochs: int = 2,
    lr: float = 5e-5,
    clip_tau: float | None = 1.0,
    max_gen_tokens: int = 1024,
    rollout_batch_size: int = 8,
) -> tuple[Any, dict[str, Any]]:
    """Arm E: Exact OPSD (Zhao et al., ICML 2026) with batched on-policy rollouts & frozen teacher."""
    torch.manual_seed(42)
    student = make_lora_student(base_model_path, student_device)
    teacher = AutoModelForCausalLM.from_pretrained(
        base_model_path,
        dtype=torch.bfloat16,
    ).to(teacher_device)
    teacher.eval()
    for p in teacher.parameters():
        p.requires_grad_(False)

    teacher_digest_before = digest_torch_module(teacher)
    guard = FrozenTeacherGuard(teacher_digest_before)

    opt = torch.optim.AdamW([p for p in student.parameters() if p.requires_grad], lr=lr)
    torch.cuda.reset_peak_memory_stats(student_device)
    torch.cuda.reset_peak_memory_stats(teacher_device)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    t0 = time.monotonic()
    clipped_losses: list[float] = []
    unclipped_kls: list[float] = []
    opt_steps = 0
    clipped_entries_total = 0
    eligible_tokens_total = 0
    student_forward_tokens = 0
    teacher_forward_tokens = 0
    generated_tokens_total = 0

    for ep in range(epochs):
        for b_start in range(0, len(train_rows), max(1, rollout_batch_size)):
            batch = train_rows[b_start : b_start + max(1, rollout_batch_size)]
            s_prompt_texts = []
            t_prompt_texts = []
            for r in batch:
                prompts = build_opsd_prompts(r["problem"], r["solution"])
                sp = format_chat(tokenizer, prompts["student_prompt"])
                tp = format_chat(tokenizer, prompts["teacher_prompt"])
                if r["solution"] in sp:
                    raise RuntimeError("privileged reference solution leaked into student prompt")
                s_prompt_texts.append(sp)
                t_prompt_texts.append(tp)

            # 1. Batched on-policy student rollouts y ~ p_S(. | x)
            student.eval()
            student.config.use_cache = True
            prev_pad = tokenizer.padding_side
            tokenizer.padding_side = "left"
            enc = tokenizer(s_prompt_texts, return_tensors="pt", padding=True).to(student_device)
            padded_prompt_len = enc["input_ids"].shape[1]
            with torch.no_grad():
                gen_out = student.generate(
                    **enc,
                    max_new_tokens=max_gen_tokens,
                    do_sample=True,
                    temperature=0.7,
                    top_p=0.95,
                    pad_token_id=tokenizer.pad_token_id,
                )
            tokenizer.padding_side = prev_pad

            # Extract unpadded token IDs per trajectory (exact token IDs, never re-encoded text)
            rollouts = []
            for i, (sp, tp) in enumerate(zip(s_prompt_texts, t_prompt_texts)):
                gen = gen_out[i, padded_prompt_len:]
                eos_pos = (gen == tokenizer.eos_token_id).nonzero(as_tuple=False)
                if eos_pos.numel() > 0:
                    gen = gen[: int(eos_pos[0].item()) + 1]
                gen_ids = gen.tolist()
                if not gen_ids:
                    continue
                s_ids = tokenizer(sp, add_special_tokens=False)["input_ids"]
                t_ids = tokenizer(tp, add_special_tokens=False)["input_ids"]
                rollouts.append((s_ids, t_ids, gen_ids))

            del enc, gen_out
            if not rollouts:
                continue

            # 2. Exact full-vocab forward KL accumulation across batch
            student.train()
            student.config.use_cache = False
            opt.zero_grad(set_to_none=True)
            denom = float(len(rollouts))

            for s_prompt_ids, t_prompt_ids, gen_ids in rollouts:
                generated_tokens_total += len(gen_ids)
                s_full = torch.tensor([s_prompt_ids + gen_ids], dtype=torch.long, device=student_device)
                t_full = torch.tensor([t_prompt_ids + gen_ids], dtype=torch.long, device=teacher_device)
                L_s = len(s_prompt_ids)
                L_t = len(t_prompt_ids)
                T = len(gen_ids)

                with torch.no_grad():
                    t_logits_all = teacher(input_ids=t_full).logits[0]
                    t_logits_aligned = t_logits_all[L_t - 1 : L_t + T - 1].detach()

                s_logits_all = student(input_ids=s_full).logits[0]
                s_logits_aligned = s_logits_all[L_s - 1 : L_s + T - 1]
                mask = torch.ones((T,), dtype=torch.long, device=student_device)

                opsd = torch_opsd_forward_kl_loss(
                    teacher_logits=t_logits_aligned,
                    student_logits=s_logits_aligned,
                    assistant_mask=mask,
                    clip_tau=clip_tau,
                    chunk_size=32,
                )
                loss = opsd["loss"]
                (loss / denom).backward()

                clipped_losses.append(float(loss.item()))
                unclipped_kls.append(float(opsd["mean_unclipped_kl"]))
                clipped_entries_total += int(opsd["clipped_entries"])
                eligible_tokens_total += int(opsd["eligible_tokens"])
                student_forward_tokens += int(s_full.shape[1])
                teacher_forward_tokens += int(t_full.shape[1])

                del t_logits_all, t_logits_aligned, s_logits_all, s_logits_aligned, loss

            torch.nn.utils.clip_grad_norm_(student.parameters(), 1.0)
            opt.step()
            opt_steps += 1
            print(
                f"  [OPSD ep={ep} step={opt_steps}] batch_kl={sum(unclipped_kls[-len(rollouts):])/len(rollouts):.4f} "
                f"gen_toks={generated_tokens_total}",
                flush=True,
            )

    # Verify frozen teacher bit-exactness after training
    teacher_digest_after = digest_torch_module(teacher)
    guard.assert_frozen(teacher_digest_after)

    wall = time.monotonic() - t0
    peak_s_gb = torch.cuda.max_memory_allocated(student_device) / (1024 ** 3)
    peak_t_gb = torch.cuda.max_memory_allocated(teacher_device) / (1024 ** 3)
    n_params = sum(p.numel() for p in student.parameters())

    del teacher
    gc.collect()
    torch.cuda.empty_cache()

    student.config.use_cache = True
    return student, {
        "arm": "E_OPSD",
        "trajectories": len(clipped_losses),
        "optimizer_steps": opt_steps,
        "batch_size": rollout_batch_size,
        "epochs": epochs,
        "lr": lr,
        "clip_tau": clip_tau,
        "max_gen_tokens": max_gen_tokens,
        "initial_clipped_loss": round(clipped_losses[0], 4) if clipped_losses else None,
        "final_clipped_loss": round(clipped_losses[-1], 4) if clipped_losses else None,
        "initial_unclipped_kl": round(unclipped_kls[0], 4) if unclipped_kls else None,
        "final_unclipped_kl": round(unclipped_kls[-1], 4) if unclipped_kls else None,
        "mean_unclipped_kl": round(sum(unclipped_kls) / len(unclipped_kls), 4) if unclipped_kls else None,
        "clipped_vocab_entries_total": clipped_entries_total,
        "generated_tokens_total": generated_tokens_total,
        "eligible_loss_tokens": eligible_tokens_total,
        "student_forward_tokens": student_forward_tokens,
        "teacher_forward_tokens": teacher_forward_tokens,
        "approx_total_flops": int(
            2 * n_params * generated_tokens_total
            + 6 * n_params * student_forward_tokens
            + 2 * n_params * teacher_forward_tokens
        ),
        "teacher_digest_before": teacher_digest_before,
        "teacher_digest_after": teacher_digest_after,
        "teacher_verified_frozen": teacher_digest_before == teacher_digest_after,
        "wall_seconds": round(wall, 3),
        "peak_vram_gb_student": round(peak_s_gb, 3),
        "peak_vram_gb_teacher": round(peak_t_gb, 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="Output directory outside repo")
    parser.add_argument("--n-train", type=int, default=64)
    parser.add_argument("--n-val", type=int, default=16)
    parser.add_argument("--n-test", type=int, default=48)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--lr", type=float, default=5e-5)
    parser.add_argument("--clip-tau", type=float, default=1.0)
    parser.add_argument("--eval-max-tokens", type=int, default=1536)
    parser.add_argument("--gen-max-tokens", type=int, default=1024)
    parser.add_argument("--rollout-batch-size", type=int, default=8)
    parser.add_argument("--eval-batch-size", type=int, default=8)
    args = parser.parse_args()

    os.environ["HF_HOME"] = os.path.expanduser("~/mala-runs/hf-cache")
    out_dir = pathlib.Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    snapshot_path = str(
        pathlib.Path.home()
        / "mala-runs/hf-cache/hub/models--Qwen--Qwen3-1.7B/snapshots"
        / MODEL_REV
    )
    if not pathlib.Path(snapshot_path).exists():
        snapshot_path = MODEL_ID

    student_dev = "cuda:0"
    teacher_dev = "cuda:1" if torch.cuda.device_count() > 1 else "cuda:0"
    print(
        f"M4 OPSD math repro: student={student_dev} ({torch.cuda.get_device_name(0)}), "
        f"teacher={teacher_dev} ({torch.cuda.get_device_name(1 if teacher_dev == 'cuda:1' else 0)})",
        flush=True,
    )

    tokenizer = AutoTokenizer.from_pretrained(snapshot_path)
    splits = build_disjoint_splits(n_train=args.n_train, n_val=args.n_val, n_test=args.n_test)

    # 1. Evaluate Base (Arm A)
    print("=== Evaluating Arm A (Base Qwen3-1.7B bf16) ===", flush=True)
    base_model = AutoModelForCausalLM.from_pretrained(snapshot_path, dtype=torch.bfloat16).to(student_dev)
    base_val = evaluate_arm(base_model, tokenizer, splits["val"], student_dev, args.eval_max_tokens, args.eval_batch_size)
    base_test = evaluate_arm(base_model, tokenizer, splits["held_out_test"], student_dev, args.eval_max_tokens, args.eval_batch_size)
    print(
        f"Base val={base_val['passed']}/{base_val['n_problems']} (trunc={base_val['truncated_count']}) "
        f"test={base_test['passed']}/{base_test['n_problems']} (trunc={base_test['truncated_count']})",
        flush=True,
    )
    del base_model
    gc.collect()
    torch.cuda.empty_cache()

    # 2. Train & evaluate SFT (Arm D)
    print("=== Training Arm D (SFT LoRA r=16 on reference solutions) ===", flush=True)
    sft_model, sft_train_stats = train_sft(
        snapshot_path,
        tokenizer,
        splits["train"],
        student_dev,
        epochs=args.epochs,
        lr=args.lr,
        grad_accum=args.rollout_batch_size,
    )
    sft_val = evaluate_arm(sft_model, tokenizer, splits["val"], student_dev, args.eval_max_tokens, args.eval_batch_size)
    sft_test = evaluate_arm(sft_model, tokenizer, splits["held_out_test"], student_dev, args.eval_max_tokens, args.eval_batch_size)
    sft_model.save_pretrained(out_dir / "adapter_sft")
    print(
        f"SFT  val={sft_val['passed']}/{sft_val['n_problems']} (trunc={sft_val['truncated_count']}) "
        f"test={sft_test['passed']}/{sft_test['n_problems']} (trunc={sft_test['truncated_count']}) stats={sft_train_stats}",
        flush=True,
    )
    del sft_model
    gc.collect()
    torch.cuda.empty_cache()

    # 3. Train & evaluate OPSD (Arm E)
    print("=== Training Arm E (OPSD LoRA r=16, exact forward KL + pointwise clip) ===", flush=True)
    opsd_model, opsd_train_stats = train_opsd(
        snapshot_path,
        tokenizer,
        splits["train"],
        student_dev,
        teacher_dev,
        epochs=args.epochs,
        lr=args.lr,
        clip_tau=args.clip_tau,
        max_gen_tokens=args.gen_max_tokens,
        rollout_batch_size=args.rollout_batch_size,
    )
    opsd_val = evaluate_arm(opsd_model, tokenizer, splits["val"], student_dev, args.eval_max_tokens, args.eval_batch_size)
    opsd_test = evaluate_arm(opsd_model, tokenizer, splits["held_out_test"], student_dev, args.eval_max_tokens, args.eval_batch_size)
    opsd_model.save_pretrained(out_dir / "adapter_opsd")
    print(
        f"OPSD val={opsd_val['passed']}/{opsd_val['n_problems']} (trunc={opsd_val['truncated_count']}) "
        f"test={opsd_test['passed']}/{opsd_test['n_problems']} (trunc={opsd_test['truncated_count']}) stats={opsd_train_stats}",
        flush=True,
    )
    del opsd_model
    gc.collect()
    torch.cuda.empty_cache()

    # Paired task-level comparisons on untouched held-out test split
    contrasts = {}
    arms_test = {"Base": base_test["items"], "SFT": sft_test["items"], "OPSD": opsd_test["items"]}
    for a, b in [("Base", "SFT"), ("Base", "OPSD"), ("SFT", "OPSD")]:
        diffs = task_level_paired_differences(arms_test[a], arms_test[b])
        contrasts[f"{a} -> {b}"] = {
            "paired_permutation": paired_permutation_test(diffs, seed=42),
            "cluster_bootstrap_ci": cluster_bootstrap_ci(diffs, seed=42),
        }

    report = {
        "experiment": "M4_OPSD_reduced_budget_math_reproduction",
        "replication_label": "reduced_budget_local_reproduction_not_full_table2",
        "model_id": MODEL_ID,
        "model_revision": MODEL_REV,
        "dataset": "HuggingFaceH4/MATH-500 (Levels 3-5, disjoint train/val/held_out_test)",
        "hardware": {
            "student_device": f"{student_dev} ({torch.cuda.get_device_name(0)})",
            "teacher_device": f"{teacher_dev} ({torch.cuda.get_device_name(1 if teacher_dev == 'cuda:1' else 0)})",
            "torch_version": torch.__version__,
        },
        "config": vars(args),
        "split_sizes": {k: len(v) for k, v in splits.items()},
        "split_ids": {k: [r["unique_id"] for r in v] for k, v in splits.items()},
        "training": {"SFT": sft_train_stats, "OPSD": opsd_train_stats},
        "eval_summary": {
            "Base": {
                "val": {k: v for k, v in base_val.items() if k != "items"},
                "held_out_test": {k: v for k, v in base_test.items() if k != "items"},
            },
            "SFT": {
                "val": {k: v for k, v in sft_val.items() if k != "items"},
                "held_out_test": {k: v for k, v in sft_test.items() if k != "items"},
            },
            "OPSD": {
                "val": {k: v for k, v in opsd_val.items() if k != "items"},
                "held_out_test": {k: v for k, v in opsd_test.items() if k != "items"},
            },
        },
        "held_out_contrasts": contrasts,
        "held_out_items": arms_test,
    }
    report_path = out_dir / "m4_opsd_report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"M4_REPORT={report_path}", flush=True)


if __name__ == "__main__":
    main()
