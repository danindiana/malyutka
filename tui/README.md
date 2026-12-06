# malyutka-tui

A [ratatui](https://ratatui.rs) front end for Malyutka, styled after the
[Hermes Agent](https://github.com/NousResearch/hermes-agent) terminal UI:
bordered banner, `┊` tool feed, kawaii spinner, status bar and a `❯` prompt
with slash-command completion.

It is a separate crate and changes nothing in the Nim core. Each task spawns
`malyutka run --json` and renders its JSONL event stream; it never writes the
journal or session files (`/journal` and `/doctor` just show the CLI's output).

```
cd tui && cargo build --release
./target/release/malyutka-tui --malyutka-bin ../malyutka --provider mock
```

Options: `--malyutka-bin --skin --provider --model --base-url --ollama [uses $OLLAMA_HOST or 127.0.0.1:11434] --allow-shell/--no-shell --allow-files/--no-files --allow-sysinfo/--no-sysinfo --allow-netdiag/--no-netdiag --allow-memory/--no-memory --allow-process/--no-process --skills/--no-skills --web/--no-web --allow-netrepair/--no-netrepair --mcp --unconfined-host --personality --context-window`.

**Local models:** `/model` (or `/models`) opens a filterable picker of the models Ollama has installed (`GET /api/tags`; embedding models hidden). Navigate with `↑`/`↓` (including key repeat and wrap-around), `PgUp`/`PgDn`, `Home`/`End`, `Tab`/`Shift+Tab`, or `Ctrl+N`/`Ctrl+P`; type to filter (`Ctrl+U` clears). Enter sets provider `ollama`, the base URL and the model for subsequent runs. `/model <name>` sets one directly.
Skins (15): `default` (Hermes gold), `warsaw`, `nato`, `mono`, `ares`, `poseidon`, `slate`, `sisyphus`, `charizard`, `dracula`, `nord`, `gruvbox`, `solarized`, `matrix`, and the light `daylight`. `/skin` or F2 opens a selector with live preview (Enter applies, Esc restores); `/skin <name>` or `--skin <name>` sets one directly.

Keys: Enter send · Alt+Enter / Ctrl+J / trailing `\` newline · Tab complete ·
Up/Down history · PgUp/PgDn scroll · Ctrl+C clear → stop run → (twice) quit · Ctrl+D quit.

Commands: `/help /new /clear /undo /retry /sessions /resume /memory /personality /tools /websetup /netdiag /netrepair /model /models /provider /baseurl /shell /host /skin /verbose
/statusbar /history /journal /doctor /stop /quit`.

**Multi-turn:** each prompt is a new `malyutka run`, resumed from the previous one with `--resume:<run id>`
(harness 0.5.0+), so the model keeps the conversation. `/new` starts fresh, `/undo` drops the last turn
(and resumes from the one before), `/retry` re-runs its prompt, `/resume <id>` continues any saved session.
The TUI never writes session files; undo is just "resume the earlier run again".

**Approvals:** runs use `--approvals:stdin`. An ASK opens a modal (once / session / always / deny, with the
harness's countdown; unanswered = deny). **Tools:** `shell` (sandboxed, auto-off with a warning if `bwrap` is unavailable), `files` (`list_files`, `read_file`, `search_files`, `write_file`, `patch`, `todo`), `sysinfo` (read-only host OS/CPU/RAM/filesystem `df -i` inode counts & workspace stats), `netdiag` (read-only host network troubleshooting: `ping`, `dns_lookup`, `traceroute`, `tcp_probe`, `http_probe`, `interfaces`, `routes`, `neighbors`, `dns_config`, `nm_status`, `link_stats`, `sockets`, `logs`, `overview`), `process`, `memory`, `skills`, and `web` are **on by default** in the TUI (disable with `--no-*` or toggle in-app with `/tools files|shell|sysinfo|netdiag|memory|process|skills|mcp|web|netrepair|host`). Patches show a red/green diff, `todo` shows a checklist. Use `/host` (or `--unconfined-host`) only when you explicitly want host shell access; every B4 host shell command prompts for approval in the modal.

**Network repair:** when `/run/netrepair/netrepair.sock` exists on the host, `--allow-netrepair` defaults on in the TUI (override with `--no-netrepair` or `/tools netrepair`). The agent gets the fixed-verb `net_repair` tool (`diag`/`help` run read-only; mutating repair verbs prompt for approval in the modal) and sandboxed commands get `/run/netrepair` mounted read-only. You can also run `/netrepair [verb]` directly from the TUI prompt.

## Web search

Web tools (`web_fetch`, `web_search`) are on by default; `--no-web` or `/tools web` turns them off. Every web call still
asks. Search needs a backend: with no `web.json` the default is a local SearXNG at `127.0.0.1:18888`. If nothing answers
there the TUI says so at startup; type `/websetup` to start one in docker (no account, no key, loopback only).
