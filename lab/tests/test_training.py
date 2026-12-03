"""Tests for M4 OPSD, M5 SDPO hindsight, and M6 OPD/counterfactuals."""
import math
import unittest

from training.opd.counterfactual import (
    PairedCounterfactualTrial,
    assign_randomized_guard_episodes,
    check_opd_vocabulary_alignment,
    estimate_intervention_value,
)
from training.opsd.objective import (
    FrozenTeacherGuard,
    build_opsd_prompts,
    classify_token_category,
    opsd_full_vocab_loss,
    opsd_sampled_token_pg_loss,
)
from training.sdpo.hindsight import (
    build_sdpo_turn_sample,
    compress_environmental_feedback,
    validate_sdpo_batch,
)


class TrainingModulesTests(unittest.TestCase):
    def test_opsd_forward_kl_orientation_and_numerical_grad(self):
        t_logits = [[2.0, 0.5, -1.0], [0.1, 1.8, -0.4]]
        s_logits = [[0.2, 0.7, 0.1], [1.2, -0.3, 0.5]]
        mask = [0, 1]  # position 0 masked out, position 1 active

        fwd = opsd_full_vocab_loss(t_logits, s_logits, mask, divergence="forward_kl")
        rev = opsd_full_vocab_loss(t_logits, s_logits, mask, divergence="reverse_kl")
        self.assertNotAlmostEqual(fwd.loss, rev.loss, places=4)
        self.assertGreater(fwd.loss, 0.0)
        self.assertEqual(fwd.eligible_tokens, 1)
        self.assertEqual(fwd.teacher_grad_norm, 0.0)
        self.assertEqual(fwd.per_token_losses[0], 0.0)
        self.assertEqual(fwd.student_logit_grads[0], (0.0, 0.0, 0.0))

        # Finite-difference gradient check for unclipped forward KL.
        eps = 1e-6
        for j in range(3):
            s_plus = [list(row) for row in s_logits]
            s_minus = [list(row) for row in s_logits]
            s_plus[1][j] += eps
            s_minus[1][j] -= eps
            lp = opsd_full_vocab_loss(t_logits, s_plus, mask, divergence="forward_kl").loss
            lm = opsd_full_vocab_loss(t_logits, s_minus, mask, divergence="forward_kl").loss
            num_g = (lp - lm) / (2 * eps)
            self.assertAlmostEqual(fwd.student_logit_grads[1][j], num_g, places=5)

    def test_opsd_pointwise_clipping_and_negative_loss_property(self):
        # Construct distributions where one vocab entry has large positive l_v
        # and another has negative l_v (p_S(v) > p_T(v)); pointwise clipping
        # caps the positive spike and can make total clipped loss negative (zhao26be §4.3.3).
        t_logits = [[4.0, 1.0, -3.0]]
        s_logits = [[-2.0, 4.0, -3.0]]
        mask = [1]
        tau = 0.05
        res = opsd_full_vocab_loss(t_logits, s_logits, mask, divergence="forward_kl", clip_tau=tau)
        self.assertGreater(res.clipped_entries, 0)
        self.assertLess(res.loss, 0.0)  # explicitly verifies §4.3.3 negative clipped loss!

        # Finite-difference check for pointwise-clipped gradient!
        eps = 1e-6
        for j in range(3):
            s_plus = [list(s_logits[0])]
            s_minus = [list(s_logits[0])]
            s_plus[0][j] += eps
            s_minus[0][j] -= eps
            lp = opsd_full_vocab_loss(t_logits, s_plus, mask, divergence="forward_kl", clip_tau=tau).loss
            lm = opsd_full_vocab_loss(t_logits, s_minus, mask, divergence="forward_kl", clip_tau=tau).loss
            num_g = (lp - lm) / (2 * eps)
            self.assertAlmostEqual(res.student_logit_grads[0][j], num_g, places=5)

    def test_opsd_frozen_teacher_guard_and_prompts_and_pg(self):
        d0 = FrozenTeacherGuard.digest_parameters({"w": [1.0, 2.0]})
        guard = FrozenTeacherGuard(d0)
        guard.assert_frozen(d0)
        d1 = FrozenTeacherGuard.digest_parameters({"w": [1.0, 2.0001]})
        with self.assertRaises(ValueError):
            guard.assert_frozen(d1)

        prompts = build_opsd_prompts("Compute 2+2", "2+2=4")
        self.assertNotIn("2+2=4", prompts["student_prompt"])
        self.assertIn("2+2=4", prompts["teacher_prompt"])

        self.assertEqual(classify_token_category("Therefore,"), "style")
        self.assertEqual(classify_token_category("integer"), "math")
        self.assertEqual(classify_token_category("42"), "math")

        pg = opsd_sampled_token_pg_loss([[1.0, 0.0]], [[0.0, 1.0]], [0], [1])
        self.assertTrue(math.isfinite(pg["loss"]))
        self.assertEqual(pg["teacher_grad_norm"], 0.0)

    def test_sdpo_hindsight_chronology_and_budget(self):
        msgs = [
            {"role": "user", "content": "fix bug"},
            {"role": "assistant", "content": "attempt 1"},
            {"role": "tool", "content": "exit 1"},
        ]
        compressed = compress_environmental_feedback("ok line\nAssertionError: expected 5 got 3\n", max_chars=40)
        self.assertTrue(compressed.startswith("AssertionError"))
        self.assertLessEqual(len(compressed), 40)

        s_fail = build_sdpo_turn_sample(
            "t1", "r1", msgs, turn_index=1, arm="compressed_hindsight",
            trajectory_succeeded=False, environmental_feedback="AssertionError: expected 5 got 3",
            feedback_available_at_step=2, char_budget=128,
        )
        s_pass = build_sdpo_turn_sample(
            "t2", "r2", msgs, turn_index=1, arm="no_feedback",
            trajectory_succeeded=True, environmental_feedback="",
            feedback_available_at_step=2, char_budget=128,
        )
        summary = validate_sdpo_batch([s_fail, s_pass])
        self.assertTrue(summary["includes_failures"])

        with self.assertRaises(ValueError):
            build_sdpo_turn_sample(
                "t1", "r1", msgs, turn_index=2, arm="compressed_hindsight",
                trajectory_succeeded=False, environmental_feedback="err",
                feedback_available_at_step=1,  # violates chronology!
            )

    def test_opd_alignment_and_counterfactual_estimator(self):
        exact = check_opd_vocabulary_alignment("tokA", "tokA", 151936, 151936, "full_vocab_logits")
        self.assertTrue(exact["exact_forward_kl_allowed"])
        text = check_opd_vocabulary_alignment("tokA", "tokA", 151936, 151936, "chat_text_feedback")
        self.assertFalse(text["exact_forward_kl_allowed"])
        self.assertEqual(text["required_arm_label"], "arm_G_text_teacher_feedback")
        topk = check_opd_vocabulary_alignment("tokA", "tokA", 151936, 151936, "topk_logprobs")
        self.assertFalse(topk["exact_forward_kl_allowed"])

        trials = [
            PairedCounterfactualTrial("t1", "s1", 1, 0.0, 1.0, 5.0, 4.0, True, True),
            PairedCounterfactualTrial("t1", "s1", 2, 0.0, 1.0, 5.0, 4.0, True, True),
            PairedCounterfactualTrial("t2", "s2", 1, 1.0, 1.0, 5.0, 5.0, True, True),
        ]
        est = estimate_intervention_value(trials)
        self.assertEqual(est["n_tasks"], 2)
        self.assertAlmostEqual(est["delta_reward"], 0.5)

        assign = assign_randomized_guard_episodes(["t1", "t2", "t3", "t4"], seed=42)
        self.assertEqual(list(assign.values()).count("guard_enabled"), 2)
        self.assertEqual(list(assign.values()).count("student_baseline"), 2)

    def test_torch_opsd_matches_reference_exact_loss_and_grads(self):
        try:
            import torch
        except ImportError:
            self.skipTest("PyTorch not installed in this interpreter")
        from training.opsd.torch_trainer import (
            extract_boxed_answer,
            math_answers_match,
            torch_opsd_forward_kl_loss,
        )

        t_list = [[1.5, -0.4, 0.2, 3.0], [-1.0, 2.5, 0.0, 0.4], [0.3, 0.3, -2.0, 1.1]]
        s_list = [[0.1, 0.8, -0.5, 0.2], [1.2, -0.3, 0.7, -0.1], [-0.2, 0.5, 0.4, 0.9]]
        mask = [0, 1, 1]

        for tau in (None, 0.25, 0.05):
            ref = opsd_full_vocab_loss(t_list, s_list, mask, divergence="forward_kl", clip_tau=tau)
            t_ten = torch.tensor(t_list, dtype=torch.float32, requires_grad=True)
            s_ten = torch.tensor(s_list, dtype=torch.float32, requires_grad=True)
            m_ten = torch.tensor(mask, dtype=torch.long)

            out = torch_opsd_forward_kl_loss(t_ten, s_ten, m_ten, clip_tau=tau, chunk_size=1)
            out["loss"].backward()

            self.assertAlmostEqual(float(out["loss"].item()), ref.loss, places=5)
            self.assertEqual(out["eligible_tokens"], ref.eligible_tokens)
            self.assertEqual(out["clipped_entries"], ref.clipped_entries)
            # Teacher gradient must remain strictly None (detached).
            self.assertIsNone(t_ten.grad)
            for row_t, row_ref in zip(s_ten.grad.tolist(), ref.student_logit_grads):
                for g_t, g_ref in zip(row_t, row_ref):
                    self.assertAlmostEqual(g_t, g_ref, places=5)

        self.assertEqual(extract_boxed_answer("Therefore \\boxed{\\frac{3}{4}}."), "\\frac{3}{4}")
        self.assertTrue(math_answers_match("\\dfrac{3}{4}", "\\frac{3}{4}"))
        self.assertTrue(math_answers_match("42.0", "42"))
        self.assertFalse(math_answers_match(None, "42"))


if __name__ == "__main__":
    unittest.main()
