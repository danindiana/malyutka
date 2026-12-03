# MALA-01 / M8.1 baseline laboratory

**Version 0.1.0 — pilot only.** Python 3.10+ standard library; Linux, Malyutka 0.10.0-compatible executable, bubblewrap and a local model server. No model training, weight edits or promotion are implemented. The runner leaves the trusted Nim kernel unchanged. See `../spec/SPEC-012-adaptive-learning.md`.

## Install and run

Extract the archive at the root of a clean Malyutka checkout; it adds `lab/` and the new spec only. Review the files and do not overwrite unrelated work. Build Malyutka (`nimble build -y`) and confirm `./malyutka doctor` before proceeding. Do not waive confinement. The independent verifier also runs its own preflight before each attempt and before evaluating the patch. The lab requires the genuine local server to be controlled by the operator, not a proxy to a remote provider.

From the checkout root:

```sh
nimble build -y
./malyutka doctor
cd lab
python3 -m unittest discover -s tests -v
cp profile.example.json profile.local.json
# Edit profile.local.json: replace placeholders with actual model/backend configuration.
# Set local_no_forwarding=true only after confirming the server is genuinely local.
# Start local Ollama or another OpenAI-compatible backend and verify the selected model tag.
python3 -m mala01.runner \
  --binary ../malyutka \
  --provider ollama \
  --model qwen3.5:0.8b \
  --base-url http://127.0.0.1:11434 \
  --profile profile.local.json \
  --seed 101 --seed 102 --repeats 2 \
  --out "$HOME/mala-runs/0.8b-dev-001"
```

The `--out` directory must not exist. The example yields 16 attempts (4 families × 2 fixture seeds × 2 repetitions). Start with `--family clamp --seed 101 --repeats 1` for a single smoke test. Choose a new output directory and adjust the model and profile for each run. Model tags are examples; check availability locally. The profile is operator-supplied metadata, not an attestation verified by the runner. Current Malyutka CLI cannot set model sampling seeds or token limits, so use a pinned backend and record actual settings. No external network calls are made by this Python program; the harness contacts the specified loopback HTTP endpoint. Local server behavior is outside the runner's control.

## Outputs

- `manifest.json`: run settings, model/server profile and harness binary hash.
- `<task>-rNNN/workspace/`: disposable candidate workspace.
- `<task>-rNNN/state/`: Malyutka state/journal, separate from workspace.
- `<task>-rNNN/agent.stdout`, `.stderr`: JSONL events and diagnostics; `export.stdout`, `.stderr`: raw trajectory export.
- `<task>-rNNN/trajectory.json`: validated `trajectory/1` record when available.
- `<task>-rNNN/result.json`: independent oracle score, agent status, journal metrics, and failure classification.
- `summary.json`: all-attempt and evaluable-only rates, per-family summary.

Exit 2 means one or more infrastructure errors (or invalid CLI arguments), not a model performance conclusion. A completed journal action is not a correct answer. A patch that passes all tests after a step-budget halt is functional success but not operational success. The runner sets an output-file-size limit on the harness subprocess, and CPU/address-space/file limits on verifier processes. It passes a minimal environment, uses independent read-only workspace mounts for verification, and never evaluates generated Python on the host. These safeguards are not a formal sandbox certification; run in an isolated test account or VM, with no production credentials or services and trusted local model server. In particular the CLI's ordinary sandbox behavior and resource handling still apply. Do not use untrusted binaries or altered sandbox tools. This pilot is not a security boundary against a hostile operator or a compromised provider.

## Verification status

Unit tests exercise deterministic fixtures, strict JSON scoring, wire-state parsing, all-attempt accounting, mocked agent/export/verifier orchestration, fail-closed preflight, and actual subprocess timeout. No Nim compiler or bubblewrap was installed in the authoring container, so no real Malyutka process, real bubblewrap verifier, local model, GPU, or integration benchmark was run there. Validate the actual integration on your Linux host before collecting results. Verify `summary.json` and inspect traces for the first few attempts. The proposed milestone is explicitly not complete until a real live pilot passes.

The public fixture generator is intentionally simple; its 24 checks per task are not 24 independent statistical observations. Split and analyze by task. Seed choices in this example are development seeds, not a confirmatory holdout. The lab does not implement paired inference seeds, replay, actual token accounting, or the confirmatory analysis described in the spec.
