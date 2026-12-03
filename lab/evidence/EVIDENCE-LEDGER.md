# Malyutka Adaptive — M0 Evidence Ledger & Provenance Audit

- **Protocol:** MALA-01 v0.1.0
- **Pinned repository:** `https://github.com/danindiana/malyutka` @ `78296a8` (`v0.10.0`)
- **Nim authority kernel modified:** `False`
- **Total indexed sources (`BIBLIOGRAPHY.tsv`):** 81
- **Verification breakdown:** `{"NOT_FETCHED": 78, "VERIFIED_LOCAL_ARCHIVE": 1, "VERIFIED_LOCAL_PDF": 1, "VERIFIED_LOCAL_REPO": 1}`
- **Category breakdown:** `{"A": 6, "G": 6, "N": 11, "R": 24, "S": 14, "W": 16, "X": 4}`

## Epistemic guardrails

- No primary source confirms that Gemini 4 Neon uses OPSD, WSP, HyperThink, or weight-space micromachines.
- All prior benchmark metrics remain `AUTHOR_REPORTED_NOT_REPRODUCED_LOCALLY` until reproduced under local MALA-01 controls.
- Unfetched papers remain `NOT_FETCHED`; no unavailable algorithm is invented.

## Verified MALA-01 v0.1.0 archive files

| File | Status | SHA-256 |
|---|---|---|
| `lab/README.md` | `OK` | `1f58ff5c53090fdb18de22c60e2a7d234aab8cc94f4606d861dcea03f0cb69b2` |
| `lab/mala01/__init__.py` | `OK` | `7587f00faf2c31b61c31305319dee6468cfd65f6fff9bfa5e4035ebe3ef415bd` |
| `lab/mala01/runner.py` | `OK` | `98ef149f09c4d23c48d2bb4c1e023075a3d331e1223ce21dda373c707f873587` |
| `lab/mala01/tasks.py` | `OK` | `e494e5e8ac1a849518d7161a56923459d0f1f79d4788f160d13e46fe17918db6` |
| `lab/profile.example.json` | `OK` | `cd2eeb25677d0081c2eedeec5dd18b66411b4a2808bf3af81033a1485286f42e` |
| `lab/tests/test_pilot.py` | `OK` | `9bfc5ef193fd0789d95de761e9f215ffc9d8f7941f976a70313598bcc6f6673a` |
| `spec/SPEC-012-adaptive-learning.md` | `OK` | `444dc24e3c590e7cbdc9b2a055cf94a4fcdcc1de32ae7171237dfa1cf50e0156` |

## Extracted primary evidence claims (R01 & epistemic bounds)

| Claim | Source | Location | Mechanism | Author-reported result | Reproduction status | Limitations |
|---|---|---|---|---|---|---|
| `CLM-R01-01` | `R01` | pp. 4-5, §3.2, Eq. (6)-(8), Alg. 1 | Full-vocabulary forward KL distillation KL(p_T(.|x, y*, y_hat<n) || p_S(.|x, y_hat<n)) on student rollouts with frozen initial teacher and student-only gradients. | Table 2 Avg@12 mean (AIME24/AIME25/HMMT25): 1.7B 37.1->43.4; 4B 61.2->63.6; 8B 61.8->64.8. SFT degraded all three scales (35.8, 58.6, 59.8). | `AUTHOR_REPORTED_NOT_REPRODUCED_LOCALLY` | Best-checkpoint averages (every 20 steps up to 100); math benchmarks only (not coding agents); 8x A100/H100 hardware; 1024 vs 8x16k max generation cap does not prove 125x FLOP savings. |
| `CLM-R01-02` | `R01` | p. 5 §3.2 & p. 8 §4.3.3, Fig. 4, Table 7 | Per-token pointwise f-divergence clipping: sum_{v in V} min(l^(f)_{n,v}, tau) before aggregating across vocabulary. | Stabilizes training and prevents performance collapse within 100 steps; note clipped training loss can become negative (§4.3.3). | `OBJECTIVE_UNIT_TESTED_NO_GPU_RUN` | Paper notes tau was not tuned (Appendix B p. 13); exact tau value lives in external code repo (github.com/siyan-zhao/OPSD), not printed in PDF. |
| `CLM-R01-03` | `R01` | p. 7 §4.3.1, Table 3 | Divergence choice comparison: Forward KL vs Reverse KL vs JSD (beta=0.5). | Forward KL: 43.9 (step 50), 41.1 (step 100); Reverse KL: 37.5 / 35.0; JSD(0.5): 36.9 / 39.0. | `AUTHOR_REPORTED_NOT_REPRODUCED_LOCALLY` | Single model size (1.7B) and single benchmark (AIME25). |
| `CLM-R01-04` | `R01` | pp. 8-9 §4.3.5, Table 4 | Full-vocabulary logit distillation vs sampled-token policy-gradient advantage (Eq. 9). | Full-vocab: 84.1 AIME25 / 60.0 HMMT25 vs sampled-token: 82.1 / 57.3. | `AUTHOR_REPORTED_NOT_REPRODUCED_LOCALLY` | Higher peak memory for full-vocabulary logits; math only. |
| `CLM-NEON-00` | `N01` | MODEL-SYLLABUS.md §0 & BIBLIOGRAPHY.md | Epistemic provenance guard regarding Gemini 4 Neon. | No primary source establishes that Gemini 4 Neon uses OPSD, WSP, HyperThink, or weight-space micromachines. | `VERIFIED_POLICY_CONSTRAINT` | Neon is motivation only, never a confirmed architectural replication target. |

## Consolidated source index (`BIBLIOGRAPHY.tsv`)

| ID | Year | State | Title | PDF / Landing |
|---|---|---|---|---|
| `N01` | 2026 | `NOT_FETCHED` | Gemini 4 Neon — Model Card | https://deepmind.google/models/model-cards/gemini-4-neon/ |
| `N02` | 2026 | `NOT_FETCHED` | Gemini 4 Neon Safety & Security Report | https://storage.googleapis.com/deepmind-media/gemini/gemini_4_neon_safety_report.pdf |
| `N03` | 2026 | `NOT_FETCHED` | Introducing Gemini 4 Neon | https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-4-neon/ |
| `N04` | 2026 | `NOT_FETCHED` | Gemini 4 Neon evaluation methodology | https://deepmind.google/models/evals-methodology/gemini-4-neon/ |
| `N05` | 2026 | `NOT_FETCHED` | Gemini 4 Carbon — Model Card | https://deepmind.google/models/model-cards/gemini-4-carbon/ |
| `N06` | 2026 | `NOT_FETCHED` | Gemini 4 Argon — Model Card | https://deepmind.google/models/model-cards/gemini-4-argon/ |
| `N07` | 2026 | `NOT_FETCHED` | Gemini 4 family training data disclosure | https://storage.googleapis.com/transparencyreport/report-downloads/pdf-report-ii_Gemini_4_2026-10-13_2026-10-13_en_v1.pdf |
| `N08` | 2026 | `NOT_FETCHED` | Gemini 4 Argon Safety & Security Report | https://storage.googleapis.com/deepmind-media/gemini/gemini_4_safety_report.pdf |
| `N09` | 2026 | `NOT_FETCHED` | Gemini 4 Carbon Safety & Security Report | https://storage.googleapis.com/deepmind-media/gemini/gemini_4_carbon_safety_report.pdf |
| `N10` | 2026 | `NOT_FETCHED` | Gemini 4 Hydrogen Safety & Security Report | https://storage.googleapis.com/deepmind-media/gemini/gemini_4_hydrogen_safety_report.pdf |
| `N11` | 2026 | `NOT_FETCHED` | Gemini 3.1 Deep Think | https://deepmind.google/models/gemini/deep-think/ |
| `R01` | 2026 | `VERIFIED_LOCAL_PDF` | Self-Distilled Reasoner: On-Policy Self-Distillation for Large Language Models | https://raw.githubusercontent.com/mlresearch/v306/main/assets/zhao26be/zhao26be.pdf |
| `R02` | 2026 | `NOT_FETCHED` | Aligned, Orthogonal or In-conflict: When can we safely optimize Chain-of-Thought? | https://arxiv.org/pdf/2603.30036 |
| `R03` | 2024 | `NOT_FETCHED` | Training Language Models to Self-Correct via Reinforcement Learning (SCoRe) | https://arxiv.org/pdf/2409.12917 |
| `R04` | 2023 | `NOT_FETCHED` | On-Policy Distillation of Language Models: Learning from Self-Generated Mistakes | https://arxiv.org/pdf/2306.13649 |
| `R05` | 2023 | `NOT_FETCHED` | Beyond Human Data: Scaling Self-Training for Problem-Solving with Language Models | https://arxiv.org/pdf/2312.06585 |
| `R06` | 2023 | `NOT_FETCHED` | Reinforced Self-Training (ReST) for Language Modeling | https://arxiv.org/pdf/2308.08998 |
| `R07` | 2022 | `NOT_FETCHED` | Chain-of-Thought Prompting Elicits Reasoning in Large Language Models | https://arxiv.org/pdf/2201.11903 |
| `R08` | 2022 | `NOT_FETCHED` | Self-Consistency Improves Chain of Thought Reasoning in Language Models | https://arxiv.org/pdf/2203.11171 |
| `R09` | 2022 | `NOT_FETCHED` | Large Language Models Are Zero-Shot Reasoners | https://arxiv.org/pdf/2205.11916 |
| `R10` | 2022 | `NOT_FETCHED` | STaR: Bootstrapping Reasoning With Reasoning | https://arxiv.org/pdf/2203.14465 |
| `R11` | 2023 | `NOT_FETCHED` | AlphaCode 2 Technical Report | https://deepmind.google/AlphaCode2_Tech_Report.pdf |
| `R12` | 2024 | `NOT_FETCHED` | Scaling LLM Test-Time Compute Optimally can be More Effective than Scaling Model Parameters | https://arxiv.org/pdf/2408.03314 |
| `R13` | 2025/2026 | `NOT_FETCHED` | Olympiad-level formal mathematical reasoning with reinforcement learning (AlphaProof) | https://www.nature.com/articles/s41586-025-09833-y.pdf |
| `R14` | 2026 | `NOT_FETCHED` | From Reasoning to Agentic: Credit Assignment in Reinforcement Learning for Large Language Models | https://arxiv.org/pdf/2604.09459 |
| `R15` | 2026 | `NOT_FETCHED` | Token-Level Credit Assignment via In-Context Value Learning | https://arxiv.org/pdf/2611.35388 |
| `R16` | 2026 | `NOT_FETCHED` | How Does Reasoning Flow? Tracing Attention-Induced Information Flow for Targeted RL in LLMs | https://raw.githubusercontent.com/mlresearch/v306/main/assets/dong26f/dong26f.pdf |
| `R17` | 2026 | `NOT_FETCHED` | Surprising Success, Repeated Failure: Entropy-Guided Credit Assignment for Exploration in LLM Reasoning | https://arxiv.org/pdf/2609.33781 |
| `R18` | 2026 | `NOT_FETCHED` | Entropy-Aware On-Policy Distillation of Language Models | https://raw.githubusercontent.com/mlresearch/v306/main/assets/jin26e/jin26e.pdf |
| `R19` | 2026 | `NOT_FETCHED` | Learning from Think-Mode Advantage via On-Policy Distillation | https://arxiv.org/pdf/2609.37044 |
| `R20` | 2026 | `NOT_FETCHED` | Solving Without Stopping: On-Policy Distillation at Small Scale | https://arxiv.org/pdf/2609.37326 |
| `R21` | 2025 | `NOT_FETCHED` | OpenThoughts: Data Recipes for Reasoning Models | https://arxiv.org/pdf/2506.04178 |
| `R22` | 2026 | `NOT_FETCHED` | Rethinking On-Policy Distillation of Large Language Models | https://arxiv.org/pdf/2604.13016 |
| `R23` | 2026 | `NOT_FETCHED` | Monitoring Monitorability | https://raw.githubusercontent.com/mlresearch/v306/main/assets/guan26h/guan26h.pdf |
| `R24` | 2026 | `NOT_FETCHED` | Reasoning Models Struggle to Control their Chains of Thought | https://raw.githubusercontent.com/mlresearch/v306/main/assets/yueh-han26a/yueh-han26a.pdf |
| `A01` | 2026 | `NOT_FETCHED` | Reinforcement Learning via Self-Distillation | https://arxiv.org/pdf/2601.20802 |
| `A02` | 2026 | `NOT_FETCHED` | Multi-Turn Agent Self-Distillation with Compressed Hindsight | https://arxiv.org/pdf/2606.11559 |
| `A03` | 2026 | `NOT_FETCHED` | Look Ahead Before You Distill: Future Trajectory Validation of Teacher Guidance for Agentic On-Policy Distillation | https://arxiv.org/pdf/2608.01953 |
| `A04` | 2026 | `NOT_FETCHED` | What and When to Distill: Selective Hindsight Distillation for Multi-Turn Agents | https://arxiv.org/pdf/2605.19447 |
| `A05` | 2026 | `NOT_FETCHED` | Self-Distillation Enables Continual Learning | https://raw.githubusercontent.com/mlresearch/v306/main/assets/shenfeld26a/shenfeld26a.pdf |
| `A06` | 2026 | `NOT_FETCHED` | Self-Evolving Agents through Privileged Retrospective Distillation | https://arxiv.org/pdf/2610.27495 |
| `W01` | 2026 | `NOT_FETCHED` | Sparks of Weight-Space Programming: LLMs can natively read & write neural network weights | https://rikiyat.github.io/blog/weight-space-programming/ |
| `W02` | 2026 | `NOT_FETCHED` | Weight-Space Micromachines: Brain Implants for LLMs | https://papail.io/papers/wsm/ |
| `W03` | 2026 | `NOT_FETCHED` | HyperThink: Text-to-Parameter Hypernetworks for Efficient Reasoning | https://arxiv.org/pdf/2610.03039 |
| `W04` | 2026 | `NOT_FETCHED` | Steering Out of the Loop: Does Weight-Space Programming Add Reasoning Ability? | https://arxiv.org/pdf/2611.38097 |
| `W05` | 2026 | `NOT_FETCHED` | How Much Weight Can Your LLM Bench? Benchmarking Weight-Space Programming on Open Language Models | https://arxiv.org/pdf/2611.36676 |
| `W06` | 2026 | `NOT_FETCHED` | Edits Without Abilities | https://arxiv.org/pdf/2611.39858 |
| `W07` | 2026 | `NOT_FETCHED` | Language Models Can Rewrite Their Own Weights | https://arxiv.org/pdf/2611.21885 |
| `W08` | 2026 | `NOT_FETCHED` | Recursive Self-Editing | https://arxiv.org/pdf/2611.29513 |
| `W09` | 2026 | `NOT_FETCHED` | Self-WSP | https://arxiv.org/pdf/2611.28833 |
| `W10` | 2026 | `NOT_FETCHED` | Replicating and Extending Weight-Space Programming: Frontier LLMs Compile Programs into Weights and Read Input Layers | https://arxiv.org/pdf/2611.21449 |
| `W11` | 2026 | `NOT_FETCHED` | Looped Weight-Space Programming: LLM-Written Transformers for Long Algorithmic Reasoning | https://mbzuai-oryx.github.io/LoopedWSP/index.html |
| `W12` | 2023 | `NOT_FETCHED` | Tracr: Compiled Transformers as a Laboratory for Interpretability | https://arxiv.org/pdf/2301.05062 |
| `W13` | 2026 | `NOT_FETCHED` | Sparks of Weight-Space Programming: Response to Comments | https://weightspaceprogramming.tech/research/sparks-response-to-comments/ |
| `W14` | 2026 | `NOT_FETCHED` | Program-as-Weights | https://arxiv.org/pdf/2607.02512 |
| `W15` | 2026 | `NOT_FETCHED` | Doc-to-LoRA: Learning to Instantly Internalize Contexts | https://raw.githubusercontent.com/mlresearch/v306/main/assets/charakorn26a/charakorn26a.pdf |
| `W16` | 2026 | `NOT_FETCHED` | SHINE | https://arxiv.org/pdf/2602.06358 |
| `S01` | 2017 | `NOT_FETCHED` | Attention Is All You Need | https://arxiv.org/pdf/1706.03762 |
| `S02` | 2017 | `NOT_FETCHED` | Outrageously Large Neural Networks: The Sparsely-Gated Mixture-of-Experts Layer | https://arxiv.org/pdf/1701.06538 |
| `S03` | 2020 | `NOT_FETCHED` | GShard: Scaling Giant Models with Conditional Computation and Automatic Sharding | https://arxiv.org/pdf/2006.16668 |
| `S04` | 2021 | `NOT_FETCHED` | Switch Transformers: Scaling to Trillion Parameter Models with Simple and Efficient Sparsity | https://arxiv.org/pdf/2101.03961 |
| `S05` | 2021 | `NOT_FETCHED` | GLaM: Efficient Scaling of Language Models with Mixture-of-Experts | https://arxiv.org/pdf/2112.06905 |
| `S06` | 2022 | `NOT_FETCHED` | Unified Scaling Laws for Routed Language Models | https://arxiv.org/pdf/2202.01169 |
| `S07` | 2021 | `NOT_FETCHED` | Hash Layers for Large Sparse Models | https://arxiv.org/pdf/2106.04426 |
| `S08` | 2021 | `NOT_FETCHED` | Scaling Vision with Sparse Mixture of Experts | https://arxiv.org/pdf/2106.05974 |
| `S09` | 2024 | `NOT_FETCHED` | Mixtral of Experts | https://arxiv.org/pdf/2401.04088 |
| `S10` | 2022 | `NOT_FETCHED` | ST-MoE: Designing Stable and Transferable Sparse Expert Models | https://arxiv.org/pdf/2202.08906 |
| `S11` | 2022 | `NOT_FETCHED` | Mixture-of-Experts with Expert Choice Routing | https://arxiv.org/pdf/2202.09368 |
| `S12` | 2022 | `NOT_FETCHED` | LIMoE: Learning Multiple Modalities with One Sparse Mixture-of-Experts Model | https://arxiv.org/pdf/2206.02770 |
| `S13` | 2023 | `NOT_FETCHED` | From Sparse to Soft Mixture of Experts | https://arxiv.org/pdf/2308.00951 |
| `S14` | 2022 | `NOT_FETCHED` | A Review of Sparse Expert Models in Deep Learning | https://arxiv.org/pdf/2209.01667 |
| `G01` | 2023 | `NOT_FETCHED` | Gemini: A Family of Highly Capable Multimodal Models | https://arxiv.org/pdf/2312.11805 |
| `G02` | 2024 | `NOT_FETCHED` | Gemini 1.5: Unlocking Multimodal Understanding Across Millions of Tokens of Context | https://arxiv.org/pdf/2403.05530 |
| `G03` | 2025 | `NOT_FETCHED` | Gemini 2.5: Pushing the Frontier with Advanced Reasoning, Multimodality, Long Context, and Next Generation Agentic Capabilities | https://arxiv.org/pdf/2507.06261 |
| `G04` | 2026 | `NOT_FETCHED` | Accelerating Mathematical and Scientific Discovery with Gemini Deep Think | https://deepmind.google/blog/accelerating-mathematical-and-scientific-discovery-with-gemini-deep-think/ |
| `G05` | 2026 | `NOT_FETCHED` | Aletheia: Mathematical research agent | https://math.berkeley.edu/~fengt/Aletheia.pdf |
| `G06` | 2026 | `NOT_FETCHED` | Aletheia tackles FirstProof autonomously | https://math.berkeley.edu/~fengt/FirstProof.pdf |
| `X01` | 2026 | `VERIFIED_LOCAL_REPO` | Malyutka repository | https://github.com/danindiana/malyutka |
| `X02` | 2026 | `NOT_FETCHED` | Independent Claude replication of Sparks | https://github.com/MatinKhajavi/Weight-Space-Programming |
| `X03` | 2026 | `NOT_FETCHED` | Critical analysis of the WSP intervention | https://zhi0467.github.io/posts/2026/post6/ |
| `X04` | 2026 | `VERIFIED_LOCAL_ARCHIVE` | MALA-01 v0.1.0 frozen experimental protocol | MALA-01-v0.1.0.zip |
