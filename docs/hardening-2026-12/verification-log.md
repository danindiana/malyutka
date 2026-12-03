# Verification Log — 2026-12-02 Hardening Session

- **Commit:** `960d620` (`security: harden filetools, SSRF/web, terminal output, IPC, and TUI`)
- **Host toolchain:** Linux x86_64 · Nim 2.2.12 · bubblewrap 0.6.1 · Cargo / Rust 1.98.1 · Graphviz 2.43.0

## Commands & Results

| Suite | Command | Result |
|---|---|---|
| Native build (`malyutka` + `malyutka_web`) | `nimble build -y` | PASS |
| Sandbox, limits & web helper probe | `./malyutka doctor` | PASS (`bwrap OK`, `systemd user scope OK`, `helper OK (TLS ready, sandboxed)`) |
| All 11 Nim unit, invariant, adversarial, latch, session, compaction, process, skills, MCP & web suites | `nimble test` | PASS (0 failures, including new regression tests) |
| End-to-end CLI integration (strict provider, SIGKILL, journal tamper, races, MCP, skills, web, TUI launcher) | `tests/integration.sh ./malyutka` | **83 passed, 0 failed** |
| Live-battery assertion self-test | `python3 -I tests/m2_live_check_selftest.py` | **13 passed, 0 failed** |
| Certifier self-test (8 scenarios against stand-in model) | `tests/m12-selftest.sh` | **25 passed, 0 failed** |
| Rust TUI formatting | `cd tui && cargo fmt --check` | PASS |
| Rust TUI linter | `cd tui && cargo clippy --all-targets -- -D warnings` | PASS (0 warnings) |
| Rust TUI unit tests | `cd tui && cargo test` | **41 passed, 0 failed** |
| Source release hygiene (no committed binaries or unexpected executables) | `tmp=$(mktemp -d) && tools/release.sh "$tmp" && rm -rf "$tmp"` | PASS |
| Diagram rendering | `cd docs/diagrams && for f in 18_*.dot 19_*.dot 20_*.dot 21_*.dot 22_*.dot; do b="${f%.dot}"; dot -Tpng -Gdpi=160 "$f" -o "$b.png"; dot -Tsvg "$f" -o "$b.svg"; done` | PASS (5 `.dot` → 5 `.png` + 5 `.svg`) |
