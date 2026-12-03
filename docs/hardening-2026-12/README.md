# Security & Reliability Hardening — December 2026 (`960d620`)

This folder documents the full security and reliability audit and hardening pass conducted on **2026-12-02** across the Nim harness (`src/`), sandboxed web helper (`malyutka_web`), and Rust TUI (`tui/`), landed in commit `960d620`.

- **Companion references:**
  - [Threat & Defense Matrix](threat-matrix.md) — every finding mapped to attack class, file, defense, and regression test
  - [Verification Log](verification-log.md) — exact commands and test results across Nim, CLI integration, certifier self-test, and Rust TUI
  - [Diagram sources (`../diagrams/`)](../diagrams/) — Graphviz `.dot` sources plus rendered `.svg` and `.png` images (`18`–`22`)

---

## Overview

![Hardening overview](../diagrams/18_hardening_overview.svg)

*Formats: [SVG](../diagrams/18_hardening_overview.svg) · [PNG](../diagrams/18_hardening_overview.png) · [DOT](../diagrams/18_hardening_overview.dot)*

Every defense in Malyutka must be concrete, minimal, and pinned by a test that fails if the defense is removed. This audit reviewed all 26 Nim source files and 9 Rust TUI files (~10.4k LOC) and hardened five boundaries without adding external dependencies or breaking Nim 1.6.14 / 2.2.x compatibility:

1. **Workspace file-tool containment & sandbox broker (Invariant I13)**
2. **Web egress, IPv6 SSRF/metadata floor & HTTP/1.1 framing (Invariant I18)**
3. **Terminal escape-sequence neutralization, approval UX & policy layers (Invariant I14)**
4. **State-directory integrity, commitment-latch timing & provider resilience (Invariants I7, L1–L5)**
5. **Rust TUI local IPC, modal isolation & rendering hygiene (`tui/`)**

---

## 1 · Workspace File-Tool Containment & Sandbox Broker

![File-tool FD traversal](../diagrams/19_filetools_fd_traversal.svg)

*Formats: [SVG](../diagrams/19_filetools_fd_traversal.svg) · [PNG](../diagrams/19_filetools_fd_traversal.png) · [DOT](../diagrams/19_filetools_fd_traversal.dot)*

### Findings & Defenses

- **Intermediate symlink & TOCTOU traversal in `search_files` (`src/malyutka/filetools.nim`):**
  Previously `searchFilesTool` checked `symlinkExists` only on the final component of `ws.path / sub` and walked files using `walkDirRec` on string paths. An intermediate symlink (`evil_link/subdir`) could escape the workspace during traversal, and concurrent workspace swaps could race string resolution.
  - **Fix:** `search_files` now walks every directory component from the validated workspace directory descriptor `ws.fd` via `openat(O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_DIRECTORY)`, enumerates entries via `fdopendir`/`readdir` (sorted, skipping `.git`, capped at depth 64), vets each entry with `fstatat(..., AT_SYMLINK_NOFOLLOW)`, and opens regular files directly from the open directory fd.
  - **Bonus fix:** Replaced the broken `endsWith(glob.replace("*", ""))` check with a linear-time iterative wildcard matcher (`matchGlob`) supporting `*` and `?` anywhere in the filename.
- **FIFO blocking DoS in `read_file`, `patch`, and `search_files` (`src/malyutka/filetools.nim`):**
  A sandboxed shell command can create a named pipe (`mkfifo`) inside the workspace. Opening it with `O_RDONLY` without `O_NONBLOCK` blocked the harness indefinitely before `fstat` could check `S_ISREG`.
  - **Fix:** All workspace file reads now pass `O_NONBLOCK` to `openat`, immediately verify `S_ISREG(st.st_mode)` via `fstat`, and reject non-regular files without blocking.
- **Permission widening on atomic writes & patches (`src/malyutka/filetools.nim`):**
  Previously `writeInWorkspace` always created replacement temp files with mode `0644`, silently widening `0600` files (e.g., `.env` or keys) to world-readable and stripping `+x` from executable scripts.
  - **Fix:** `writeInWorkspace` inspects the existing target via `fstatat(..., AT_SYMLINK_NOFOLLOW)`, creates the temp file privately (`0600`) when overwriting an existing regular file, restores the exact existing mode with `fchmod` before `fsync`/`renameat`, uses per-process monotonic temp names, and `fsync`s the parent directory fd.
- **Predictable `/tmp` probe directory & `fork` fd leak (`src/malyutka/sandbox.nim`):**
  `probeBwrap` previously created `/tmp/malyutka-probe-<pid>` in world-writable `/tmp`, allowing local pre-creation/symlink DoS, and `spawnClean` leaked `pipeFds` on `fork() < 0`.
  - **Fix:** Switched `probeBwrap` to atomic `0700` `mkdtemp`, and closed both pipe descriptors on `fork()` error.

---

## 2 · Web Egress, IPv6 SSRF & HTTP/1.1 Framing

![Web SSRF and HTTP hardening](../diagrams/20_ipv6_ssrf_and_http_hardening.svg)

*Formats: [SVG](../diagrams/20_ipv6_ssrf_and_http_hardening.svg) · [PNG](../diagrams/20_ipv6_ssrf_and_http_hardening.png) · [DOT](../diagrams/20_ipv6_ssrf_and_http_hardening.dot)*

### Findings & Defenses

- **IPv6 embedded-IPv4 SSRF & metadata-floor bypasses (`src/malyutka/urlsafety.nim`):**
  `embeddedV4` covered `::ffff:a.b.c.d`, `64:ff9b::/96`, and `2002::/16`, leaving deprecated IPv4-compatible IPv6 (`::/96`, e.g. `::169.254.169.254` and `::127.0.0.1`), RFC 2765 IPv4-translated (`::ffff:0:0:0/96`), RFC 8215 local-use NAT64 (`64:ff9b:1::/48`), and ORCHID (`2001:10::/28`, `2001:20::/28`) unblocked. Additionally, `loopbackHost` compared literal `h == "::1"` and missed expanded spellings like `0:0:0:0:0:0:0:1`.
  - **Fix:** Extended `embeddedV4`, `v6Reason`, and `metadataFloor` to catch all five IPv4-in-IPv6 forms plus ORCHID, and updated `loopbackHost` to inspect parsed IPv6 address bytes.
- **URL-encoded credential parameter bypass & narrow token matching (`src/malyutka/urlsafety.nim`):**
  `secretInUrl` checked raw query parameter names without URL-decoding (`?%74oken=abc` bypassed `SecretNames`), and `secretInText` did not tokenize on `&`, `?`, or `/`.
  - **Fix:** URL-decode query parameter names before matching, tokenize search text on `&`, `?`, `/` as well, and expand credential pattern detection to cover `glpat-`, `AIza`, `ASIA`, `sk_live_`/`rk_live_`, `ghu_`/`ghr_`, `xoxs-`/`xoxa-`, `npm_`, `pypi-`, and EC/DSA/PGP PEM private keys.
- **HTTP/1.1 client framing & monotonic deadlines (`src/malyutka/httpfetch.nim`, `src/malyutka/web.nim`, `src/malyutka/websetup.nim`):**
  - `readHeaderBlock` discarded `leftover` bytes on subsequent reads inside the `1xx` informational response loop (dropping pipelined `200 OK` bytes) and did not bound the count of `1xx` responses. Fixed by preserving `leftover` across calls and capping informational responses at 5.
  - Checked **all** `Transfer-Encoding` headers (not only the first), restricted chunk-size parsing to strict hex digits (preventing `parseHexInt` quirks like `+`, `_`, `0x`), verified `\r\n` chunk terminators, reset `POST` to `GET` across redirects, and migrated timeouts to `getMonoTime()`.
  - Validated `web-setup` port bounds (`1..65535`) and used monotonic readiness deadlines.
- **HTML `<pre>` control-char smuggling & header-token defanging (`src/malyutka/htmltext.nim`, `src/malyutka/web.nim`):**
  `htmlToText` stripped control characters in regular text but passed raw bytes (including `\x1b` ESC) inside `<pre>`. It now strips all control bytes except `\n` and `\t` inside `<pre>`, and `web.nim` strips control bytes and defangs `finalUrl`, `contentType`, and `title` in the `[web_fetch ...]` envelope.

---

## 3 · Terminal Escape Neutralization, Approval UX & Policy Layers

![Terminal and TUI trust boundary](../diagrams/21_terminal_and_tui_trust.svg)

*Formats: [SVG](../diagrams/21_terminal_and_tui_trust.svg) · [PNG](../diagrams/21_terminal_and_tui_trust.png) · [DOT](../diagrams/21_terminal_and_tui_trust.dot)*

### Findings & Defenses

- **Terminal escape & BiDi spoofing in TTY approvals and console logs (`src/malyutka/events.nim`, `src/malyutka/approval.nim`):**
  `ttyApprover` wrote `req.tool`, `$req.args`, and unescaped `req.reason` (which embeds model-supplied `web_search` queries) directly to `/dev/tty`, and `consoleSink` wrote event details to stderr. A prompt-injected model could emit ANSI cursor/clear sequences (`\x1b[2A\x1b[2K`), carriage returns, UTF-8 C1 CSI (`U+009B`), or Unicode BiDi override characters (`U+202E`) to forge a benign approval prompt.
  - **Fix:** Added `sanitizeTerminal` in `events.nim` to escape C0 (`0x00`–`0x1F`), DEL (`0x7F`), UTF-8 C1 (`U+0080`–`U+009F`), and Unicode BiDi override/isolate controls (`U+200E`–`U+200F`, `U+202A`–`U+202E`, `U+2066`–`U+2069`) into visible `\xHH`/`\uXXXX` notation across both `ttyApprover` and `consoleSink`, plus UTF-8-safe truncation in `short`.
- **Monotonic approval timeouts & non-blocking allowlist reads (`src/malyutka/approval.nim`):**
  Switched `readLineTimeout` and `stdinApprover` from wall-clock `epochTime()` to `getMonoTime()`, added `O_NONBLOCK` before `fstat` in `readAllowlist`, and enforced `MaxAllowlistBytes` inside the `posix.read` loop.
- **Expanded dangerous shell & sensitive path prompts (`src/malyutka/policy.nim`):**
  Tokenized shell command separators (`;`, `|`, `&`, `(`, `)`) so chained `echo ok;rm -rf ../outside` triggers ASK, added `| python`/`| perl`/`| dash`/`| /bin/sh` sinks to `pipesToShell`, and added `.git`, `.npmrc`, `.netrc`, `.pypirc`, `.gitconfig`, `.gitmodules`, `id_ecdsa`, and `id_dsa` to `sensitivePath`.

---

## 4 · State Integrity, Commitment-Latch Timing & Provider Resilience

![State, latch, and provider integrity](../diagrams/22_state_latch_provider_integrity.svg)

*Formats: [SVG](../diagrams/22_state_latch_provider_integrity.svg) · [PNG](../diagrams/22_state_latch_provider_integrity.png) · [DOT](../diagrams/22_state_latch_provider_integrity.dot)*

### Findings & Defenses

- **Commitment-latch `JInt` timestamp expiry bug (`src/malyutka/latch.nim`):**
  `recordProblem` accepted `{JFloat, JInt}` for `t`, but `scanLatchContent` called `r["t"].getFloat`, which returns `0.0` for `JInt` nodes in Nim `std/json`. An integer timestamp on a `use` record decoded as `0.0 <= expiresAt`, bypassing TTL expiration validation.
  - **Fix:** Decoded `JInt` as `float(r["t"].getInt)` and added collision retry in `grant()`.
- **Uniform non-blocking, ownership & size-cap hygiene across all state readers:**
  Added `O_NONBLOCK` before `fstat` (preventing FIFO hangs), `S_ISREG` + `st_uid == getuid()` checks, and strict in-loop byte caps across `journal.nim`, `latch.nim`, `session.nim` (sessions + archives), `memory.nim` (plus `fsync` error checks), and `config.nim` (plus `JObject` and numeric-bound validation).
- **Skills directory pre-check (`src/malyutka/skills.nim`):**
  Checked `realDir(root)` **before** calling `walkDir(root)` in `listSkills` so a symlinked skills directory is never traversed, and verified ownership/non-group-world-writable mode in `saveSkill`.
- **Startup placement order & MCP shutdown guarantee (`src/malyutka.nim`):**
  Moved `checkJournalPlacement(cfg.stateDir, cfg.cwd)` ahead of loading `web.json`, `memory.md`, and `SOUL.md` so a misplaced state directory inside the workspace is rejected before any file in it is read. Added a `defer` shutdown loop on `registry` so MCP servers are reaped even if `makeProvider(cfg)` fails before `runAgent` begins.
- **Provider credential & timeout hardening (`src/malyutka/provider.nim`, `src/malyutka/mcp.nim`, `src/malyutka/process.nim`):**
  Rejected CR/LF in `apiKey` (preventing HTTP header injection), scrubbed `p.apiKey` from HTTP error snippets, enforced the remaining monotonic request timeout on `await response.body`, updated `mcp.nim` `ClientVersion` to `0.9.0`, made `waitpid` EINTR-safe, and used UTF-8-safe truncation and monotonic timers.

---

## 5 · Rust TUI Hardening (`tui/`)

- **Ollama client hardening (`tui/src/ollama.rs`):** Rejected CR/LF, control characters, whitespace, `@`, `\`, and `/` in `host_port` (defeating `Host:` header CRLF injection), capped HTTP reads at 4 MiB (`Read::take`), added socket write timeouts, and checked exact `HTTP/1.0 200` / `HTTP/1.1 200` status lines instead of `head.contains(" 200")`.
- **Untrusted display & modal safety (`tui/src/ui/transcript.rs`, `tui/src/ui/mod.rs`, `tui/src/main.rs`, `tui/src/events.rs`):**
  Added `transcript::sanitize` to strip control and Unicode BiDi override characters across transcript items and the approval modal, wrapped multi-line `why` explanations in `draw_approval`, gated `Event::Paste` while modals or pickers are open, bounded `/memory` reads to non-symlink regular files (≤ 16 KiB), and mapped exit code `7` to `"mandate log unavailable or corrupt"`.
