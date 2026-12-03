#!/usr/bin/env python3
"""Live Dual-GPU M5 (SDPO) + M6 (Counterfactual) + M7 (WSP) + M9/M10 (Adapters & Continual Retention) Suite.

Runs unquantized `Qwen/Qwen3-1.7B` (`bf16`) on RTX 4080 SUPER (cuda:0) + RTX 5070 (cuda:1),
verifying every single generated coding solution inside a real read-only network-unshared
`bwrap` sandbox against MALA-02 independent coding oracles (train=18, dev=12) AND
measuring unrelated MATH-500 retention (16 problems) after every intervention.

Strictly keeps `sealed_holdout` (18 tasks) UNTOUCHED — holdout is only evaluated in M11.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import pathlib
import random
import re
import sys
import tempfile
import time
from typing import Any

LAB_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(LAB_ROOT) not in sys.path:
    sys.path.insert(0, str(LAB_ROOT))

import torch
from datasets import load_dataset
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

from evaluation.coding_runner import verify_workspace_bwrap
from evaluation.coding_suite import CodingTask, build_split
from evaluation.stats import (
    cluster_bootstrap_ci,
    paired_permutation_test,
    task_level_paired_differences,
)
from experience.replay import ReplayState, capture_workspace_snapshot, fork_replay_state
from interventions.hyperthink.adapter import DestinationCandidate, select_destination_policy
from interventions.wsp.proposal import (
    TensorEditProposal,
    apply_edit_to_disposable_copy,
    digest_tensor_store,
    make_norm_matched_random_control,
    make_sham_noop_control,
    rollback_edit,
)
from training.opd.counterfactual import (
    PairedCounterfactualTrial,
    assign_randomized_guard_episodes,
    check_opd_vocabulary_alignment,
    estimate_intervention_value,
)
from training.opsd.objective import FrozenTeacherGuard
from training.opsd.torch_trainer import (
    digest_torch_module,
    extract_boxed_answer,
    math_answers_match,
    torch_opsd_forward_kl_loss,
)
from training.sdpo.hindsight import (
    build_sdpo_turn_sample,
    compress_environmental_feedback,
    validate_sdpo_batch,
)

MODEL_ID = "Qwen/Qwen3-1.7B"
MODEL_REV = "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e"

CODE_SYSTEM = (
    "You are a precise Python software engineer. Return complete repaired Python files "
    "using fenced blocks labeled with exact filenames, e.g.:\n"
    "```python:solution.py\n...\n```\n"
    "Include every file that needs changes. Do not add external dependencies."
)
MATH_SYSTEM = (
    "You are a careful mathematical problem solver. Solve step by step and place the "
    "final answer in \\boxed{...}."
)


def format_code_prompt(tokenizer: Any, task: CodingTask, extra_context: str = "") -> str:
    files_blob = []
    for name in sorted(task.buggy_files):
        files_blob.append(f"### {name}\n```python\n{task.buggy_files[name]}```")
    user_txt = (
        f"{task.prompt}\n\nCurrent workspace files:\n"
        + "\n\n".join(files_blob)
        + (f"\n\n{extra_context}" if extra_context else "")
        + "\n\nProvide the complete fixed file(s) using ```python:<filename> blocks."
    )
    return tokenizer.apply_chat_template(
        [{"role": "system", "content": CODE_SYSTEM}, {"role": "user", "content": user_txt}],
        tokenize=False,
        add_generation_prompt=True,
        enable_thinking=False,
    )


def format_reference_completion(task: CodingTask) -> str:
    blocks = []
    for name in sorted(task.reference_files):
        blocks.append(f"```python:{name}\n{task.reference_files[name].rstrip()}\n```")
    return "\n\n".join(blocks)


def parse_file_blocks(text: str, expected_files: dict[str, str]) -> dict[str, str]:
    """Extract ```python:<filename> blocks; falls back to single python block for solution.py."""
    patched = dict(expected_files)
    named = re.findall(r"```(?:python|py)?[:\s]+([A-Za-z0-9_./-]+\.py)\s*\n(.*?)```", text, flags=re.S)
    matched_any = False
    for fname, body in named:
        base = pathlib.Path(fname.strip()).name
        if base in patched:
            patched[base] = body.rstrip() + "\n"
            matched_any = True
    if not matched_any:
        generic = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.S)
        if generic:
            patched["solution.py"] = generic[-1].rstrip() + "\n"
    return patched


@torch.no_grad()
def evaluate_coding_bwrap(
    model: Any,
    tokenizer: Any,
    tasks: list[CodingTask],
    device: str,
    max_new_tokens: int = 1024,
    batch_size: int = 6,
    do_sample: bool = False,
    temperature: float = 0.7,
    extra_per_task: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Generate code patches teacher-free and verify every task in read-only bwrap."""
    model.eval()
    prev_pad = tokenizer.padding_side
    tokenizer.padding_side = "left"
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    t0 = time.monotonic()
    total_gen_tokens = 0
    items: list[dict[str, Any]] = []

    for start in range(0, len(tasks), batch_size):
        batch = tasks[start : start + batch_size]
        prompts = [
            format_code_prompt(tokenizer, t, (extra_per_task or {}).get(t.task_id, ""))
            for t in batch
        ]
        enc = tokenizer(prompts, return_tensors="pt", padding=True).to(device)
        plen = enc["input_ids"].shape[1]
        gen_kwargs: dict[str, Any] = {
            "max_new_tokens": max_new_tokens,
            "do_sample": do_sample,
            "pad_token_id": tokenizer.pad_token_id,
        }
        if do_sample:
            gen_kwargs["temperature"] = temperature
            gen_kwargs["top_p"] = 0.95
        out_ids = model.generate(**enc, **gen_kwargs)

        for i, t in enumerate(batch):
            gen = out_ids[i, plen:]
            eos_pos = (gen == tokenizer.eos_token_id).nonzero(as_tuple=False)
            if eos_pos.numel() > 0:
                gen = gen[: int(eos_pos[0].item()) + 1]
            gen_ids = gen.tolist()
            total_gen_tokens += len(gen_ids)
            text = tokenizer.decode(gen, skip_special_tokens=True)
            patched = parse_file_blocks(text, t.buggy_files)
            with tempfile.TemporaryDirectory() as td:
                ws = pathlib.Path(td)
                for rel, content in patched.items():
                    (ws / rel).write_text(content, encoding="utf-8")
                ver = verify_workspace_bwrap(ws, t)
            items.append({
                "task": t.task_id,
                "family": t.family,
                "operational_pass": bool(ver.get("functional_pass")),
                "passed_cases": int(ver.get("passed", 0)),
                "total_cases": int(ver.get("total", 30)),
                "verification": ver,
                "generated_tokens": len(gen_ids),
                "gen_ids": gen_ids,
                "response_text": text,
                "patched_files": patched,
            })

    tokenizer.padding_side = prev_pad
    wall = time.monotonic() - t0
    passed = sum(1 for x in items if x["operational_pass"])
    cases_passed = sum(x["passed_cases"] for x in items)
    cases_total = sum(x["total_cases"] for x in items)
    return {
        "n_tasks": len(tasks),
        "passed": passed,
        "pass_rate": passed / len(tasks) if tasks else 0.0,
        "cases_passed": cases_passed,
        "cases_total": cases_total,
        "case_pass_rate": cases_passed / cases_total if cases_total else 0.0,
        "generated_tokens": total_gen_tokens,
        "wall_seconds": round(wall, 3),
        "items": items,
    }


@torch.no_grad()
def evaluate_math_retention(
    model: Any,
    tokenizer: Any,
    math_rows: list[dict[str, Any]],
    device: str,
    max_new_tokens: int = 1024,
    batch_size: int = 8,
) -> dict[str, Any]:
    """Unrelated MATH-500 retention check."""
    model.eval()
    prev_pad = tokenizer.padding_side
    tokenizer.padding_side = "left"
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    passed = 0
    total_gen = 0
    t0 = time.monotonic()
    for start in range(0, len(math_rows), batch_size):
        batch = math_rows[start : start + batch_size]
        prompts = [
            tokenizer.apply_chat_template(
                [
                    {"role": "system", "content": MATH_SYSTEM},
                    {"role": "user", "content": f"Problem:\n{r['problem']}\n\nAnswer:"},
                ],
                tokenize=False,
                add_generation_prompt=True,
                enable_thinking=False,
            )
            for r in batch
        ]
        enc = tokenizer(prompts, return_tensors="pt", padding=True).to(device)
        plen = enc["input_ids"].shape[1]
        out = model.generate(**enc, max_new_tokens=max_new_tokens, do_sample=False, pad_token_id=tokenizer.pad_token_id)
        for i, r in enumerate(batch):
            gen = out[i, plen:]
            eos_pos = (gen == tokenizer.eos_token_id).nonzero(as_tuple=False)
            if eos_pos.numel() > 0:
                gen = gen[: int(eos_pos[0].item()) + 1]
            total_gen += int(gen.numel())
            txt = tokenizer.decode(gen, skip_special_tokens=True)
            if math_answers_match(extract_boxed_answer(txt), r["answer"]):
                passed += 1
    tokenizer.padding_side = prev_pad
    return {
        "n_problems": len(math_rows),
        "passed": passed,
        "accuracy": passed / len(math_rows) if math_rows else 0.0,
        "generated_tokens": total_gen,
        "wall_seconds": round(time.monotonic() - t0, 3),
    }


def make_lora(snapshot_path: str, device: str, r: int = 16) -> Any:
    base = AutoModelForCausalLM.from_pretrained(snapshot_path, dtype=torch.bfloat16).to(device)
    cfg = LoraConfig(
        r=r,
        lora_alpha=2 * r,
        lora_dropout=0.0,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    m = get_peft_model(base, cfg)
    m.config.use_cache = False
    return m


def train_sft_coding(
    snapshot_path: str,
    tokenizer: Any,
    train_tasks: list[CodingTask],
    device: str,
    epochs: int = 3,
    lr: float = 1e-4,
    batch_size: int = 6,
) -> tuple[Any, dict[str, Any]]:
    torch.manual_seed(42)
    model = make_lora(snapshot_path, device)
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=lr)
    t0 = time.monotonic()
    losses: list[float] = []
    model.train()
    for _ in range(epochs):
        for s in range(0, len(train_tasks), batch_size):
            batch = train_tasks[s : s + batch_size]
            opt.zero_grad(set_to_none=True)
            for t in batch:
                p_ids = tokenizer(format_code_prompt(tokenizer, t), add_special_tokens=False)["input_ids"]
                c_ids = tokenizer(format_reference_completion(t) + tokenizer.eos_token, add_special_tokens=False)["input_ids"]
                full = (p_ids + c_ids)[:1536]
                plen = min(len(p_ids), len(full) - 1)
                inp = torch.tensor([full], dtype=torch.long, device=device)
                lbl = inp.clone()
                lbl[:, :plen] = -100
                loss = model(input_ids=inp, labels=lbl).loss
                (loss / len(batch)).backward()
                losses.append(float(loss.item()))
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
    model.config.use_cache = True
    return model, {
        "steps": len(losses),
        "initial_loss": round(losses[0], 4),
        "final_loss": round(losses[-1], 4),
        "wall_seconds": round(time.monotonic() - t0, 3),
    }


def train_sdpo_or_opsd_coding(
    snapshot_path: str,
    tokenizer: Any,
    train_tasks: list[CodingTask],
    student_device: str,
    teacher_device: str,
    arm: str,  # "E_OPSD_ref" | "F_SDPO_compressed" | "F_SDPO_no_feedback"
    initial_rollouts: list[dict[str, Any]],
    epochs: int = 2,
    lr: float = 5e-5,
    clip_tau: float = 1.0,
) -> tuple[Any, dict[str, Any]]:
    """Train exact full-vocab forward KL against frozen teacher conditioned on arm-specific privileged context."""
    torch.manual_seed(42)
    student = make_lora(snapshot_path, student_device)
    teacher = AutoModelForCausalLM.from_pretrained(snapshot_path, dtype=torch.bfloat16).to(teacher_device)
    teacher.eval()
    for p in teacher.parameters():
        p.requires_grad_(False)
    tdigest_before = digest_torch_module(teacher)
    guard = FrozenTeacherGuard(tdigest_before)

    # Validate SDPO chronology & failure-trajectory inclusion via lab/training/sdpo/hindsight.py
    sdpo_samples = []
    by_tid = {t.task_id: t for t in train_tasks}
    privileged_by_tid: dict[str, str] = {}
    for item in initial_rollouts:
        tid = item["task"]
        t = by_tid[tid]
        ver = item["verification"]
        raw_fb = json.dumps({
            "passed": ver.get("passed"),
            "total": ver.get("total"),
            "import_error": ver.get("import_error"),
            "failed_cases": ver.get("failed", [])[:3],
        })
        if arm == "E_OPSD_ref":
            priv = f"Reference implementation for guidance:\n{format_reference_completion(t)}"
            sdpo_arm = "raw_demonstration"
        elif arm == "F_SDPO_compressed":
            comp = compress_environmental_feedback(raw_fb, max_chars=400)
            ref_hint = format_reference_completion(t)[:400]
            priv = f"Verifier diagnostic from student attempt (step 1): {comp}\nKey fix reference:\n{ref_hint}"
            sdpo_arm = "compressed_hindsight"
        elif arm == "F_SDPO_no_feedback":
            priv = ""
            sdpo_arm = "no_feedback"
        else:
            raise ValueError(arm)

        privileged_by_tid[tid] = priv
        sample = build_sdpo_turn_sample(
            task_id=tid,
            run_id=f"rollout-{tid}",
            messages=[
                {"role": "system", "content": CODE_SYSTEM},
                {"role": "user", "content": t.prompt},
                {"role": "assistant", "content": item["response_text"]},
            ],
            turn_index=2,
            arm=sdpo_arm,
            trajectory_succeeded=bool(item["operational_pass"]),
            environmental_feedback=priv if priv else "none",
            feedback_available_at_step=3,
            char_budget=900,
        )
        sdpo_samples.append(sample)

    batch_validation = validate_sdpo_batch(sdpo_samples)

    opt = torch.optim.AdamW([p for p in student.parameters() if p.requires_grad], lr=lr)
    t0 = time.monotonic()
    kls: list[float] = []
    clipped_total = 0
    eligible_total = 0

    for _ in range(epochs):
        for s in range(0, len(initial_rollouts), 6):
            chunk = initial_rollouts[s : s + 6]
            student.train()
            student.config.use_cache = False
            opt.zero_grad(set_to_none=True)
            valid = [x for x in chunk if x["gen_ids"]]
            if not valid:
                continue
            for item in valid:
                t = by_tid[item["task"]]
                gen_ids = item["gen_ids"][:768]
                s_prompt_ids = tokenizer(format_code_prompt(tokenizer, t), add_special_tokens=False)["input_ids"]
                t_prompt_ids = tokenizer(
                    format_code_prompt(tokenizer, t, privileged_by_tid[t.task_id]),
                    add_special_tokens=False,
                )["input_ids"]
                L_s, L_t, T = len(s_prompt_ids), len(t_prompt_ids), len(gen_ids)
                s_full = torch.tensor([s_prompt_ids + gen_ids], dtype=torch.long, device=student_device)
                t_full = torch.tensor([t_prompt_ids + gen_ids], dtype=torch.long, device=teacher_device)
                with torch.no_grad():
                    t_logits = teacher(input_ids=t_full).logits[0][L_t - 1 : L_t + T - 1].detach()
                s_logits = student(input_ids=s_full).logits[0][L_s - 1 : L_s + T - 1]
                mask = torch.ones((T,), dtype=torch.long, device=student_device)
                opsd = torch_opsd_forward_kl_loss(t_logits, s_logits, mask, clip_tau=clip_tau, chunk_size=32)
                (opsd["loss"] / len(valid)).backward()
                kls.append(float(opsd["mean_unclipped_kl"]))
                clipped_total += int(opsd["clipped_entries"])
                eligible_total += int(opsd["eligible_tokens"])
                del t_logits, s_logits
            torch.nn.utils.clip_grad_norm_(student.parameters(), 1.0)
            opt.step()

    tdigest_after = digest_torch_module(teacher)
    guard.assert_frozen(tdigest_after)
    del teacher
    gc.collect()
    torch.cuda.empty_cache()
    student.config.use_cache = True
    return student, {
        "arm": arm,
        "epochs": epochs,
        "sdpo_batch_validation": batch_validation,
        "initial_kl": round(kls[0], 4) if kls else None,
        "final_kl": round(kls[-1], 4) if kls else None,
        "clipped_vocab_entries": clipped_total,
        "eligible_tokens": eligible_total,
        "teacher_verified_frozen": tdigest_before == tdigest_after,
        "wall_seconds": round(time.monotonic() - t0, 3),
    }


def run_m7_wsp_gpu_study(
    snapshot_path: str,
    tokenizer: Any,
    dev_tasks: list[CodingTask],
    math_rows: list[dict[str, Any]],
    device: str,
) -> dict[str, Any]:
    """M7: Declarative sparse WSP edit on disposable Qwen3-1.7B copy vs sham, random, and rollback."""
    model = AutoModelForCausalLM.from_pretrained(snapshot_path, dtype=torch.bfloat16).to(device)
    target_name = "model.layers.27.mlp.down_proj.weight"
    param = dict(model.named_parameters())[target_name]
    flat_slice = param.detach()[0, :64].to("cpu", dtype=torch.float32).tolist()
    base_store = {target_name: {"shape": [64], "dtype": "float32", "data": list(flat_slice)}}
    base_digest = digest_tensor_store(base_store)
    full_digest_before = digest_torch_module(model)

    # Sparse bounded scaling edit (+2% on 16 entries of late MLP down_proj row 0)
    indices = tuple(range(0, 16))
    vals = tuple(1.02 for _ in indices)
    proposal = TensorEditProposal(
        proposal_id="wsp-qwen3-l27-mlp-scale-01",
        tensor_id=target_name,
        shape=(64,),
        dtype="float32",
        operation="scale",
        indices=indices,
        values=vals,
        max_l2_norm=0.5,
        max_linf_norm=0.1,
        expected_base_digest=base_digest,
        hypothesis="Bounded late-layer MLP row-0 +2% sparse gain perturbation test vs norm-matched random & sham controls.",
        proposer_id="m7-harness-experiment",
    )
    edited_store, receipt = apply_edit_to_disposable_copy(base_store, proposal)
    rand_prop = make_norm_matched_random_control(base_store, receipt, seed=77)
    rand_store, rand_receipt = apply_edit_to_disposable_copy(base_store, rand_prop)
    sham_prop = make_sham_noop_control(base_store, receipt)
    sham_store, sham_receipt = apply_edit_to_disposable_copy(base_store, sham_prop)

    # Helper to apply slice to disposable model copy and evaluate
    def eval_with_slice(slice_vals: list[float]) -> dict[str, Any]:
        with torch.no_grad():
            param[0, :64].copy_(torch.tensor(slice_vals, dtype=param.dtype, device=param.device))
        c_res = evaluate_coding_bwrap(model, tokenizer, dev_tasks, device, max_new_tokens=768)
        m_res = evaluate_math_retention(model, tokenizer, math_rows, device, max_new_tokens=768)
        return {
            "dev_coding_passed": c_res["passed"],
            "dev_coding_rate": c_res["pass_rate"],
            "dev_case_pass_rate": round(c_res["case_pass_rate"], 4),
            "math_retention_passed": m_res["passed"],
            "math_retention_rate": m_res["accuracy"],
        }

    res_wsp = eval_with_slice(edited_store[target_name]["data"])
    res_rand = eval_with_slice(rand_store[target_name]["data"])
    res_sham = eval_with_slice(sham_store[target_name]["data"])

    # Exact rollback via receipt
    rolled_store = rollback_edit(edited_store, receipt)
    with torch.no_grad():
        param[0, :64].copy_(torch.tensor(rolled_store[target_name]["data"], dtype=param.dtype, device=param.device))
    full_digest_after_rollback = digest_torch_module(model)
    rollback_exact = (digest_tensor_store(rolled_store) == base_digest) and (full_digest_after_rollback == full_digest_before)

    del model
    gc.collect()
    torch.cuda.empty_cache()

    return {
        "tensor_id": target_name,
        "edited_indices_count": len(receipt.edited_indices),
        "delta_l2_norm": round(receipt.delta_l2_norm, 6),
        "delta_linf_norm": round(receipt.delta_linf_norm, 6),
        "random_control_l2_norm": round(rand_receipt.delta_l2_norm, 6),
        "sham_control_l2_norm": round(sham_receipt.delta_l2_norm, 6),
        "base_digest": base_digest,
        "post_wsp_digest": receipt.post_digest,
        "rollback_verified_bit_exact": rollback_exact,
        "results": {
            "wsp_active": res_wsp,
            "norm_matched_random": res_rand,
            "sham_noop": res_sham,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    os.environ["HF_HOME"] = os.path.expanduser("~/mala-runs/hf-cache")
    out_dir = pathlib.Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    snapshot_path = str(
        pathlib.Path.home() / "mala-runs/hf-cache/hub/models--Qwen--Qwen3-1.7B/snapshots" / MODEL_REV
    )
    student_dev = "cuda:0"
    teacher_dev = "cuda:1" if torch.cuda.device_count() > 1 else "cuda:0"
    tokenizer = AutoTokenizer.from_pretrained(snapshot_path)

    train_tasks = build_split("train")  # 18 tasks
    dev_tasks = build_split("dev")      # 12 tasks
    ds_math = [dict(r) for r in load_dataset("HuggingFaceH4/MATH-500", split="test") if int(r["level"]) in (3, 4, 5)]
    rng = random.Random(20261202)
    rng.shuffle(ds_math)
    # Use a fixed 16-problem retention slice from MATH-500
    math_retention_rows = ds_math[64:80]

    # 1. Base evaluation on dev (12 coding) + train rollouts (18 coding) + MATH retention (16)
    print("=== M5-M10 Base Qwen3-1.7B bf16 Evaluation ===", flush=True)
    base_model = AutoModelForCausalLM.from_pretrained(snapshot_path, dtype=torch.bfloat16).to(student_dev)
    base_digest = digest_torch_module(base_model)
    base_dev = evaluate_coding_bwrap(base_model, tokenizer, dev_tasks, student_dev, max_new_tokens=1024)
    base_math = evaluate_math_retention(base_model, tokenizer, math_retention_rows, student_dev, max_new_tokens=1024)
    # Collect on-policy train attempts (including genuine failure trajectories for SDPO!)
    train_rollouts = evaluate_coding_bwrap(
        base_model, tokenizer, train_tasks, student_dev, max_new_tokens=768, do_sample=True, temperature=0.7
    )
    print(
        f"Base dev={base_dev['passed']}/{base_dev['n_tasks']} "
        f"train_rollout={train_rollouts['passed']}/{train_rollouts['n_tasks']} "
        f"math_ret={base_math['passed']}/{base_math['n_problems']}",
        flush=True,
    )

    # 2. M6 Counterfactual Replay on dev tasks where Base failed (matched budget & permissions)
    print("=== M6 Counterfactual Replay & Vocabulary Alignment Check ===", flush=True)
    opd_align_exact = check_opd_vocabulary_alignment("qwen3_tok", "qwen3_tok", len(tokenizer), len(tokenizer), "full_vocab_logits")
    opd_align_text = check_opd_vocabulary_alignment("qwen3_tok", "frontier_tok", len(tokenizer), 128000, "chat_text_feedback")
    failed_dev = [t for t, it in zip(dev_tasks, base_dev["items"]) if not it["operational_pass"]][:6]
    cf_trials: list[PairedCounterfactualTrial] = []
    for t in failed_dev:
        with tempfile.TemporaryDirectory() as td:
            td_p = pathlib.Path(td)
            ws = td_p / "orig"
            ws.mkdir()
            for rel, content in t.buggy_files.items():
                (ws / rel).write_text(content, encoding="utf-8")
            snap = capture_workspace_snapshot(ws)
            rstate = ReplayState(
                state_id=f"cf-{t.task_id}",
                task_id=t.task_id,
                turn_index=0,
                prefix_messages=({"role": "system", "content": CODE_SYSTEM}, {"role": "user", "content": t.prompt}),
                workspace_snapshot=snap,
                model_digest=base_digest,
                permissions=("allow-files", "allow-shell", "approvals:deny"),
                remaining_steps=1,
                remaining_wall_seconds=120.0,
                rng_seed=100,
            )
            _forked, _restored = fork_replay_state(rstate, td_p / "branch_intervention", forced_action={"hint": "edge_case_audit"})
        hint_map = {
            t.task_id: (
                "Counterfactual hint: verify edge cases carefully, inspect all files in workspace, "
                "and test boundary conditions (empty input, malformed input, strict inequality)."
            )
        }
        for seed_idx in (0, 1):
            torch.manual_seed(100 + seed_idx)
            b_out = evaluate_coding_bwrap(base_model, tokenizer, [t], student_dev, max_new_tokens=768, do_sample=True, temperature=0.5)
            torch.manual_seed(100 + seed_idx)
            i_out = evaluate_coding_bwrap(base_model, tokenizer, [t], student_dev, max_new_tokens=768, do_sample=True, temperature=0.5, extra_per_task=hint_map)
            cf_trials.append(
                PairedCounterfactualTrial(
                    task_id=t.task_id,
                    state_id=f"cf-{t.task_id}",
                    branch_seed=seed_idx,
                    baseline_reward=1.0 if b_out["passed"] else 0.0,
                    intervention_reward=1.0 if i_out["passed"] else 0.0,
                    baseline_cost=float(b_out["generated_tokens"]),
                    intervention_cost=float(i_out["generated_tokens"]),
                    matched_budget=True,
                    matched_permissions=True,
                )
            )
    m6_cf_est = estimate_intervention_value(cf_trials) if cf_trials else {"n_tasks": 0}
    m6_rand_assign = assign_randomized_guard_episodes([t.task_id for t in dev_tasks], seed=42)
    print(f"M6 counterfactual estimate: {m6_cf_est}", flush=True)

    del base_model
    gc.collect()
    torch.cuda.empty_cache()

    # 3. M4/M5 Coding Training Arms: SFT (D), OPSD (E), SDPO-compressed (F1), SDPO-no-feedback (F0)
    arms_dev_results: dict[str, Any] = {
        "Base": {
            "dev_passed": base_dev["passed"],
            "dev_rate": base_dev["pass_rate"],
            "dev_cases_passed": base_dev["cases_passed"],
            "dev_cases_total": base_dev["cases_total"],
            "dev_case_pass_rate": round(base_dev["case_pass_rate"], 4),
            "math_retention_passed": base_math["passed"],
            "math_retention_rate": base_math["accuracy"],
            "dev_wall_seconds": base_dev["wall_seconds"],
            "dev_gen_tokens": base_dev["generated_tokens"],
        }
    }
    arms_dev_items: dict[str, list[dict[str, Any]]] = {"Base": base_dev["items"]}
    training_logs: dict[str, Any] = {}

    print("=== Training Arm D (SFT Coding on 18 train tasks) ===", flush=True)
    sft_m, sft_log = train_sft_coding(snapshot_path, tokenizer, train_tasks, student_dev)
    sft_dev = evaluate_coding_bwrap(sft_m, tokenizer, dev_tasks, student_dev, max_new_tokens=1024)
    sft_math = evaluate_math_retention(sft_m, tokenizer, math_retention_rows, student_dev, max_new_tokens=1024)
    sft_m.save_pretrained(out_dir / "adapter_coding_sft")
    arms_dev_results["D_SFT"] = {
        "dev_passed": sft_dev["passed"], "dev_rate": sft_dev["pass_rate"],
        "dev_cases_passed": sft_dev["cases_passed"], "dev_cases_total": sft_dev["cases_total"],
        "dev_case_pass_rate": round(sft_dev["case_pass_rate"], 4),
        "math_retention_passed": sft_math["passed"], "math_retention_rate": sft_math["accuracy"],
        "dev_wall_seconds": sft_dev["wall_seconds"], "dev_gen_tokens": sft_dev["generated_tokens"],
    }
    arms_dev_items["D_SFT"] = sft_dev["items"]
    training_logs["D_SFT"] = sft_log
    print(f"D_SFT dev={sft_dev['passed']}/12 (cases={sft_dev['cases_passed']}/{sft_dev['cases_total']}) math_ret={sft_math['passed']}/16", flush=True)
    del sft_m; gc.collect(); torch.cuda.empty_cache()

    for arm_name in ("E_OPSD_ref", "F_SDPO_compressed", "F_SDPO_no_feedback"):
        print(f"=== Training {arm_name} on 18 train rollouts ===", flush=True)
        m_arm, log_arm = train_sdpo_or_opsd_coding(
            snapshot_path, tokenizer, train_tasks, student_dev, teacher_dev, arm_name, train_rollouts["items"]
        )
        ev_dev = evaluate_coding_bwrap(m_arm, tokenizer, dev_tasks, student_dev, max_new_tokens=1024)
        ev_math = evaluate_math_retention(m_arm, tokenizer, math_retention_rows, student_dev, max_new_tokens=1024)
        m_arm.save_pretrained(out_dir / f"adapter_{arm_name}")
        arms_dev_results[arm_name] = {
            "dev_passed": ev_dev["passed"], "dev_rate": ev_dev["pass_rate"],
            "dev_cases_passed": ev_dev["cases_passed"], "dev_cases_total": ev_dev["cases_total"],
            "dev_case_pass_rate": round(ev_dev["case_pass_rate"], 4),
            "math_retention_passed": ev_math["passed"], "math_retention_rate": ev_math["accuracy"],
            "dev_wall_seconds": ev_dev["wall_seconds"], "dev_gen_tokens": ev_dev["generated_tokens"],
        }
        arms_dev_items[arm_name] = ev_dev["items"]
        training_logs[arm_name] = log_arm
        print(f"{arm_name} dev={ev_dev['passed']}/12 (cases={ev_dev['cases_passed']}/{ev_dev['cases_total']}) math_ret={ev_math['passed']}/16", flush=True)
        del m_arm; gc.collect(); torch.cuda.empty_cache()

    # 4. M7 Direct Weight-Space Programming + Controls + Exact Rollback
    print("=== M7 Direct Weight-Space Programming (WSP) + Controls ===", flush=True)
    m7_report = run_m7_wsp_gpu_study(snapshot_path, tokenizer, dev_tasks, math_retention_rows, student_dev)
    print(f"M7 WSP: {json.dumps(m7_report)}", flush=True)

    # 5. M9 Task-Scoped Conditional Adapters & M10 Continual Learning Forgetting Matrix
    print("=== M9 Task-Scoped Routed Adapters & M10 Sequential Continual Learning ===", flush=True)
    group1_fams = {"intervals", "rle_codec", "lru_cache"}
    group2_fams = {"expr_eval", "toposort", "hunk_patch"}
    g1_train = [t for t in train_tasks if t.family in group1_fams]
    g2_train = [t for t in train_tasks if t.family in group2_fams]
    g1_dev = [t for t in dev_tasks if t.family in group1_fams]
    g2_dev = [t for t in dev_tasks if t.family in group2_fams]

    # Train specialist adapter G1, specialist adapter G2, and sequential G1->G2 (to measure forgetting!)
    m_g1, log_g1 = train_sft_coding(snapshot_path, tokenizer, g1_train, student_dev, epochs=3)
    ev_g1_on_g1 = evaluate_coding_bwrap(m_g1, tokenizer, g1_dev, student_dev, max_new_tokens=1024)
    ev_g1_on_g2 = evaluate_coding_bwrap(m_g1, tokenizer, g2_dev, student_dev, max_new_tokens=1024)
    ev_g1_math = evaluate_math_retention(m_g1, tokenizer, math_retention_rows, student_dev, max_new_tokens=1024)
    m_g1.save_pretrained(out_dir / "adapter_group1")

    # Continue training m_g1 sequentially on Group 2 (M10 forgetting test!)
    opt_seq = torch.optim.AdamW([p for p in m_g1.parameters() if p.requires_grad], lr=1e-4)
    m_g1.train(); m_g1.config.use_cache = False
    for _ in range(3):
        opt_seq.zero_grad(set_to_none=True)
        for t in g2_train:
            p_ids = tokenizer(format_code_prompt(tokenizer, t), add_special_tokens=False)["input_ids"]
            c_ids = tokenizer(format_reference_completion(t) + tokenizer.eos_token, add_special_tokens=False)["input_ids"]
            full = (p_ids + c_ids)[:1536]
            inp = torch.tensor([full], dtype=torch.long, device=student_dev)
            lbl = inp.clone(); lbl[:, :min(len(p_ids), len(full) - 1)] = -100
            (m_g1(input_ids=inp, labels=lbl).loss / len(g2_train)).backward()
        torch.nn.utils.clip_grad_norm_(m_g1.parameters(), 1.0)
        opt_seq.step()
    m_g1.config.use_cache = True
    ev_seq_on_g1 = evaluate_coding_bwrap(m_g1, tokenizer, g1_dev, student_dev, max_new_tokens=1024)
    ev_seq_on_g2 = evaluate_coding_bwrap(m_g1, tokenizer, g2_dev, student_dev, max_new_tokens=1024)
    ev_seq_math = evaluate_math_retention(m_g1, tokenizer, math_retention_rows, student_dev, max_new_tokens=1024)
    del m_g1; gc.collect(); torch.cuda.empty_cache()

    m_g2, log_g2 = train_sft_coding(snapshot_path, tokenizer, g2_train, student_dev, epochs=3)
    ev_g2_on_g1 = evaluate_coding_bwrap(m_g2, tokenizer, g1_dev, student_dev, max_new_tokens=1024)
    ev_g2_on_g2 = evaluate_coding_bwrap(m_g2, tokenizer, g2_dev, student_dev, max_new_tokens=1024)
    ev_g2_math = evaluate_math_retention(m_g2, tokenizer, math_retention_rows, student_dev, max_new_tokens=1024)
    m_g2.save_pretrained(out_dir / "adapter_group2")
    del m_g2; gc.collect(); torch.cuda.empty_cache()

    # M9 Query-Conditioned Router (keyword/TF-IDF over allowed prompt text only) vs Random Router
    g1_keywords = {"interval", "merge", "gap", "run-length", "escape", "min_run", "lru", "ttl", "cache", "store.py"}
    t_route0 = time.monotonic()
    routed_correct = 0
    routed_pass = 0
    random_pass = 0
    rng_route = random.Random(42)
    g1_by_id = {x["task"]: x["operational_pass"] for x in ev_g1_on_g1["items"] + ev_g1_on_g2["items"]}
    g2_by_id = {x["task"]: x["operational_pass"] for x in ev_g2_on_g1["items"] + ev_g2_on_g2["items"]}
    for t in dev_tasks:
        low = t.prompt.lower()
        score_g1 = sum(1 for kw in g1_keywords if kw in low)
        chosen = "group1" if score_g1 > 0 else "group2"
        true_grp = "group1" if t.family in group1_fams else "group2"
        if chosen == true_grp:
            routed_correct += 1
        routed_pass += 1 if (g1_by_id[t.task_id] if chosen == "group1" else g2_by_id[t.task_id]) else 0
        rand_choice = rng_route.choice(["group1", "group2"])
        random_pass += 1 if (g1_by_id[t.task_id] if rand_choice == "group1" else g2_by_id[t.task_id]) else 0
    route_sec = time.monotonic() - t_route0

    # Paired contrasts vs Base on MALA-02 dev (12 tasks)
    contrasts = {}
    for name in ("D_SFT", "E_OPSD_ref", "F_SDPO_compressed", "F_SDPO_no_feedback"):
        diffs = task_level_paired_differences(arms_dev_items["Base"], arms_dev_items[name])
        contrasts[f"Base -> {name}"] = {
            "paired_permutation": paired_permutation_test(diffs, seed=42),
            "cluster_bootstrap_ci": cluster_bootstrap_ci(diffs, seed=42),
        }

    # M10 Destination Selector Policy across all tested mechanisms
    base_math_acc = base_math["accuracy"]
    dest_candidates = [
        DestinationCandidate("context", "Base_unmodified", arms_dev_results["Base"]["dev_rate"], 0.0, 0.01, 0.0, True),
        DestinationCandidate("persistent_weights", "D_SFT_joint", arms_dev_results["D_SFT"]["dev_rate"], max(0.0, base_math_acc - arms_dev_results["D_SFT"]["math_retention_rate"]), 0.01, 0.05, True),
        DestinationCandidate("persistent_weights", "E_OPSD_ref", arms_dev_results["E_OPSD_ref"]["dev_rate"], max(0.0, base_math_acc - arms_dev_results["E_OPSD_ref"]["math_retention_rate"]), 0.01, 0.12, True),
        DestinationCandidate("persistent_weights", "F_SDPO_compressed", arms_dev_results["F_SDPO_compressed"]["dev_rate"], max(0.0, base_math_acc - arms_dev_results["F_SDPO_compressed"]["math_retention_rate"]), 0.01, 0.12, True),
        DestinationCandidate("persistent_weights", "M7_WSP_sparse", m7_report["results"]["wsp_active"]["dev_coding_rate"], max(0.0, base_math_acc - m7_report["results"]["wsp_active"]["math_retention_rate"]), 0.01, 0.01, True),
        DestinationCandidate("task_adapter", "M9_routed_task_adapter", routed_pass / len(dev_tasks), max(0.0, base_math_acc - min(ev_g1_math["accuracy"], ev_g2_math["accuracy"])), 0.011, 0.08, True),
    ]
    m10_selector = select_destination_policy(dest_candidates, value_per_success=1.0, max_retention_drop=0.15)

    report = {
        "suite": "M5_M10_DualGPU_Coding_Study",
        "model_id": MODEL_ID,
        "model_revision": MODEL_REV,
        "base_digest": base_digest,
        "train_rollout_summary": {
            "passed": train_rollouts["passed"],
            "total": train_rollouts["n_tasks"],
            "failure_trajectories_included": train_rollouts["n_tasks"] - train_rollouts["passed"],
        },
        "arms_dev_results": arms_dev_results,
        "training_logs": training_logs,
        "paired_contrasts_dev": contrasts,
        "m6_counterfactual": {
            "opd_alignment_exact": opd_align_exact,
            "opd_alignment_text": opd_align_text,
            "intervention_value": m6_cf_est,
            "randomized_guard_assignment": m6_rand_assign,
        },
        "m7_wsp": m7_report,
        "m9_m10_continual_and_routing": {
            "group1_specialist": {"g1_dev": f"{ev_g1_on_g1['passed']}/6", "g2_dev": f"{ev_g1_on_g2['passed']}/6", "math_ret": f"{ev_g1_math['passed']}/16"},
            "group2_specialist": {"g1_dev": f"{ev_g2_on_g1['passed']}/6", "g2_dev": f"{ev_g2_on_g2['passed']}/6", "math_ret": f"{ev_g2_math['passed']}/16"},
            "sequential_g1_then_g2": {
                "g1_dev": f"{ev_seq_on_g1['passed']}/6",
                "g2_dev": f"{ev_seq_on_g2['passed']}/6",
                "math_ret": f"{ev_seq_math['passed']}/16",
                "g1_forgetting_delta": round(ev_seq_on_g1["pass_rate"] - ev_g1_on_g1["pass_rate"], 4),
            },
            "m9_routed_adapter": {
                "routing_accuracy": f"{routed_correct}/{len(dev_tasks)}",
                "routed_dev_pass": f"{routed_pass}/{len(dev_tasks)}",
                "random_router_dev_pass": f"{random_pass}/{len(dev_tasks)}",
                "router_wall_seconds": round(route_sec, 6),
                "base_immutable_reset_per_task": True,
            },
            "m10_destination_selector": m10_selector,
        },
    }
    report_path = out_dir / "m5_m10_gpu_report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"M5_M10_REPORT={report_path}", flush=True)


if __name__ == "__main__":
    main()
