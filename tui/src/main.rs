mod app;
mod commands;
mod events;
mod ollama;
mod runner;
mod skin;
mod ui;

use app::{App, Config, Item, Picker, SkinPick};
use crossterm::event::{self, Event, KeyCode, KeyEvent, KeyEventKind, KeyModifiers};
use runner::Msg;
use skin::Skin;
use std::sync::mpsc::{self, Receiver, Sender};
use std::time::{Duration, Instant};

const HELP: &str = "malyutka-tui — Hermes-style terminal UI for the Malyutka (9M14) harness

USAGE: malyutka-tui [OPTIONS]

  --malyutka-bin <path>   malyutka executable (default: $MALYUTKA_BIN, ./malyutka, then PATH)
  --skin <name>           one of the built-ins (see /skin in the app)
  --provider <name>       mock | openai | ollama | vllm
  --model <name>
  --base-url <url>
  --ollama [url]          use local Ollama (default $OLLAMA_HOST or 127.0.0.1:11434)
  --allow-shell / --no-shell
                          sandboxed shell tool (default ON when bwrap sandbox probe succeeds)
  --allow-files / --no-files
                          workspace file tools: list_files/read_file/search_files/write_file/patch/todo (default ON)
  --allow-sysinfo / --no-sysinfo
                          read-only host/workspace sysinfo: OS, CPU, RAM, df -i inodes, workspace stats (default ON)
  --allow-netdiag / --no-netdiag
                          read-only host network diagnostics: ping, dns_lookup, traceroute, tcp/http probe, ip, ss, nmcli, logs (default ON)
  --skills / --no-skills  skills_list / skill_view / skill_save (default ON; save asks)
  --web / --no-web        web_fetch + web_search (default ON in the TUI; every call asks; needs malyutka_web + libssl;
                          /websetup starts a local SearXNG so search needs no key)
  --allow-netrepair / --no-netrepair
                          enable host network repair via netrepaird Unix socket (default ON when /run/netrepair/netrepair.sock exists;
                          diag/help read-only, repair verbs ask)
  --mcp                   connect the MCP servers in <state>/mcp.json (sandboxed, every call asks)
  --allow-process / --no-process
                          background process tool (default ON when sandbox is available, max 4)
  --allow-memory / --no-memory
                          memory tool and inject memory.md (default ON)
  --unconfined-host       WAIVER: run shell on host instead of bwrap (default OFF; B4 calls ask in modal)
  --personality <name>    concise | teacher | kawaii | terse-ops
  --context-window <n>    model context size in tokens (compaction starts at 75%)
  -h, --help";

struct ParsedArgs {
    cfg: Config,
    skin: String,
    explicit_shell: bool,
    explicit_process: bool,
}

fn parse_args_from<I: IntoIterator<Item = String>>(args: I) -> Result<ParsedArgs, String> {
    let mut cfg = Config {
        bin: std::env::var("MALYUTKA_BIN").unwrap_or_default(),
        provider: String::new(),
        model: String::new(),
        base_url: String::new(),
        allow_shell: true,
        allow_files: true,
        allow_sysinfo: true,
        allow_netdiag: true,
        allow_memory: true,
        allow_process: true,
        allow_skills: true,
        allow_mcp: false,
        allow_web: true, // every web call still asks; --no-web turns the tools off
        allow_netrepair: std::path::Path::new("/run/netrepair/netrepair.sock").exists(),
        unconfined_host: false,
        personality: String::new(),
        context_window: None,
        compress_next: false,
        verbose: false,
        statusbar: true,
    };
    let mut skin = "default".to_string();
    let mut explicit_shell = false;
    let mut explicit_process = false;
    let mut it = args.into_iter();
    while let Some(a) = it.next() {
        let mut val = |n: &str| it.next().ok_or(format!("{n} needs a value"));
        match a.as_str() {
            "-h" | "--help" => {
                println!("{HELP}");
                std::process::exit(0);
            }
            "--malyutka-bin" => cfg.bin = val("--malyutka-bin")?,
            "--skin" => skin = val("--skin")?,
            "--provider" => cfg.provider = val("--provider")?,
            "--model" => cfg.model = val("--model")?,
            "--base-url" => cfg.base_url = val("--base-url")?,
            "--allow-shell" => {
                cfg.allow_shell = true;
                explicit_shell = true;
            }
            "--no-shell" => {
                cfg.allow_shell = false;
                explicit_shell = true;
            }
            "--allow-files" => cfg.allow_files = true,
            "--no-files" => cfg.allow_files = false,
            "--allow-sysinfo" => cfg.allow_sysinfo = true,
            "--no-sysinfo" => cfg.allow_sysinfo = false,
            "--allow-netdiag" | "--netdiag" => cfg.allow_netdiag = true,
            "--no-netdiag" => cfg.allow_netdiag = false,
            "--allow-memory" => cfg.allow_memory = true,
            "--no-memory" => cfg.allow_memory = false,
            "--allow-process" => {
                cfg.allow_process = true;
                explicit_process = true;
            }
            "--no-process" => {
                cfg.allow_process = false;
                explicit_process = true;
            }
            "--skills" => cfg.allow_skills = true,
            "--no-skills" => cfg.allow_skills = false,
            "--mcp" => cfg.allow_mcp = true,
            "--web" => cfg.allow_web = true,
            "--no-web" => cfg.allow_web = false,
            "--allow-netrepair" | "--netrepair" => cfg.allow_netrepair = true,
            "--no-netrepair" => cfg.allow_netrepair = false,
            "--unconfined-host" => {
                cfg.unconfined_host = true;
                cfg.allow_shell = true;
                explicit_shell = true;
            }
            "--personality" => cfg.personality = val("--personality")?,
            "--context-window" => {
                cfg.context_window = Some(
                    val("--context-window")?
                        .parse()
                        .map_err(|_| "--context-window needs a number".to_string())?,
                )
            }
            "--ollama" => {
                cfg.provider = "ollama".into();
                cfg.base_url = ollama::default_base();
            }
            other => return Err(format!("unknown option {other}\n\n{HELP}")),
        }
    }
    if cfg.bin.is_empty() {
        cfg.bin = if std::path::Path::new("./malyutka").is_file() {
            "./malyutka".into()
        } else {
            "malyutka".into()
        };
    }
    Ok(ParsedArgs {
        cfg,
        skin,
        explicit_shell,
        explicit_process,
    })
}

fn parse_args() -> Result<ParsedArgs, String> {
    parse_args_from(std::env::args().skip(1))
}

fn sandbox_available(doctor: &[(String, String)]) -> bool {
    doctor
        .iter()
        .find(|(k, _)| k == "sandbox")
        .is_some_and(|(_, v)| v.contains("OK"))
}

fn doctor_info(bin: &str) -> Vec<(String, String)> {
    runner::capture(bin, &["doctor"])
        .lines()
        .filter_map(|l| l.split_once(':'))
        .map(|(k, v)| (k.trim().to_string(), v.trim().to_string()))
        .filter(|(k, _)| matches!(k.as_str(), "malyutka" | "sandbox" | "netrepair" | "journal"))
        .map(|(k, v)| {
            (
                if k == "malyutka" {
                    "version".to_string()
                } else {
                    k
                },
                v,
            )
        })
        .collect()
}

fn state_dir() -> std::path::PathBuf {
    if let Ok(d) = std::env::var("MALYUTKA_STATE_DIR") {
        return d.into();
    }
    if let Ok(d) = std::env::var("XDG_STATE_HOME") {
        return std::path::Path::new(&d).join("malyutka");
    }
    std::path::Path::new(&std::env::var("HOME").unwrap_or_default()).join(".local/state/malyutka")
}

fn start_run(app: &mut App, task: String, tx: &Sender<Msg>) {
    let args = app.run_args(&task);
    app.cfg.compress_next = false;
    let item_start = app.items.len().saturating_sub(1); // the user item was just pushed
    app.reset_run_state();
    app.cur_prompt = Some((task, item_start));
    match runner::spawn(&app.cfg.bin, &args, tx.clone()) {
        Ok(h) => app.run = Some(h),
        Err(e) => {
            app.cur_prompt = None;
            app.items.push(Item::Err(format!(
                "cannot start {}: {e} (use --malyutka-bin)",
                app.cfg.bin
            )))
        }
    }
}

fn run_command(app: &mut App, line: &str, tx: &Sender<Msg>) {
    let (cmd, arg) = line
        .split_once(' ')
        .map_or((line, ""), |(c, a)| (c, a.trim()));
    match cmd {
        "/help" => {
            let t: Vec<String> = commands::COMMANDS
                .iter()
                .map(|(c, d)| format!("{c:<11} {d}"))
                .collect();
            app.note(t.join("\n"));
            app.note("keys: Enter send · Alt+Enter/Ctrl+J newline · Tab complete · PgUp/PgDn scroll · Ctrl+C clear/stop/quit");
        }
        "/new" => {
            app.items.clear();
            app.turns.clear();
            app.session = None;
            app.scroll = 0;
        }
        "/clear" => {
            app.items.clear();
            app.scroll = 0;
        }
        "/undo" | "/retry" if app.busy() => app.note("a task is running; /stop first"),
        "/undo" => match app.undo_turn() {
            Some(p) => app.set_input(p),
            None => app.note("nothing to undo"),
        },
        "/retry" => match app.undo_turn() {
            Some(p) => {
                app.items.push(Item::User(p.clone()));
                start_run(app, p, tx);
            }
            None => app.note("nothing to retry"),
        },
        "/sessions" => {
            let o = runner::capture(&app.cfg.bin, &["sessions"]);
            app.note(o.trim_end().to_string());
        }
        "/resume" if arg.is_empty() => app.note(match &app.session {
            Some(s) => format!("resuming from {s} ({} turn(s))", app.turns.len()),
            None => "no active session; the next prompt starts fresh".to_string(),
        }),
        "/resume" => {
            app.session = Some(arg.to_string());
            app.note(format!("next prompt resumes session {arg}"));
        }
        "/compress" => {
            if app.session.is_none() {
                app.note("nothing to compress: no active session yet");
            } else {
                app.cfg.compress_next = true;
                app.note("the next prompt compacts the conversation first (summary + archive)");
            }
        }
        "/ctx" => match arg.parse::<u64>() {
            Ok(n) => {
                app.cfg.context_window = Some(n);
                app.note(format!(
                    "context window = {n} tokens (0 disables compaction)"
                ));
            }
            Err(_) => app.note(match app.cfg.context_window {
                Some(n) => format!("context window = {n} tokens; set with /ctx <n>"),
                None => "context window = harness default (32768); set with /ctx <n>".to_string(),
            }),
        },
        "/search" if arg.is_empty() => app.note("usage: /search <text>"),
        "/search" => {
            let o = runner::capture(&app.cfg.bin, &["sessions", &format!("--search:{arg}")]);
            app.note(o.trim_end().to_string());
        }
        "/websetup" => {
            app.note("starting a local SearXNG with docker (first run pulls the image; this can take a minute)...");
            runner::background_notes(&app.cfg.bin, &["web-setup"], tx.clone());
        }
        "/netdiag" => {
            let parts: Vec<&str> = arg.split_whitespace().collect();
            let mut argv = vec!["netdiag"];
            if parts.is_empty() {
                argv.push("overview");
            } else {
                argv.extend(parts);
            }
            app.note(format!("{}...", argv.join(" ")));
            runner::background_notes(&app.cfg.bin, &argv, tx.clone());
        }
        "/netrepair" => {
            let verb = if arg.is_empty() { "diag" } else { arg };
            app.note(format!("netrepair {verb}..."));
            runner::background_notes(&app.cfg.bin, &["netrepair", verb], tx.clone());
        }
        "/mcp" => {
            if app.mcp.is_empty() {
                app.note("no MCP servers connected in this session (enable with /tools mcp; config: <state>/mcp.json)");
            } else {
                let lines: Vec<String> =
                    app.mcp.iter().map(|(s, st)| format!("{s}: {st}")).collect();
                app.note(lines.join("\n"));
            }
        }
        "/ps" => {
            if app.procs.is_empty() {
                app.note("no background processes in this session");
            } else {
                let lines: Vec<String> = app
                    .procs
                    .iter()
                    .map(|p| {
                        let st = if p.running {
                            "running".to_string()
                        } else {
                            format!(
                                "exited {}",
                                p.code.map_or("?".to_string(), |c| c.to_string())
                            )
                        };
                        format!("{}  {st}  {}", p.id, p.command)
                    })
                    .collect();
                app.note(lines.join("\n"));
            }
        }
        "/mandates" => {
            let o = runner::capture(&app.cfg.bin, &["mandate"]);
            app.note(o.trim_end().to_string());
            app.note("grant one with: malyutka mandate --grant --tools:shell --max-effect:B2 --actions:5 --ttl:600 --goal:'...'");
        }
        "/memory" => {
            use std::io::Read;
            let p = state_dir().join("memory.md");
            match std::fs::symlink_metadata(&p) {
                Ok(m) if !m.file_type().is_file() => {
                    app.note(format!(
                        "refusing non-regular memory file at {}",
                        p.display()
                    ));
                }
                Ok(_) => match std::fs::File::open(&p) {
                    Ok(f) => {
                        let mut t = String::new();
                        match f.take(16 * 1024).read_to_string(&mut t) {
                            Ok(_) if !t.trim().is_empty() => app.note(t.trim_end().to_string()),
                            Ok(_) => app.note("memory is empty"),
                            Err(e) => app.note(format!("cannot read {}: {e}", p.display())),
                        }
                    }
                    Err(_) => app.note(format!("no memory file at {}", p.display())),
                },
                Err(_) => app.note(format!("no memory file at {}", p.display())),
            }
        }
        "/personality" => {
            app.cfg.personality = arg.to_string();
            app.note(format!(
                "personality = {}",
                if arg.is_empty() { "(none)" } else { arg }
            ));
        }
        "/tools" => {
            match arg {
                "files" => app.cfg.allow_files = !app.cfg.allow_files,
                "shell" => app.cfg.allow_shell = !app.cfg.allow_shell,
                "sysinfo" => app.cfg.allow_sysinfo = !app.cfg.allow_sysinfo,
                "netdiag" => app.cfg.allow_netdiag = !app.cfg.allow_netdiag,
                "memory" => app.cfg.allow_memory = !app.cfg.allow_memory,
                "process" => app.cfg.allow_process = !app.cfg.allow_process,
                "skills" => app.cfg.allow_skills = !app.cfg.allow_skills,
                "mcp" => app.cfg.allow_mcp = !app.cfg.allow_mcp,
                "web" => app.cfg.allow_web = !app.cfg.allow_web,
                "netrepair" => app.cfg.allow_netrepair = !app.cfg.allow_netrepair,
                "host" => {
                    app.cfg.unconfined_host = !app.cfg.unconfined_host;
                    if app.cfg.unconfined_host {
                        app.cfg.allow_shell = true;
                    }
                }
                _ => {}
            }
            app.note(format!(
                "tools: files={} shell={} sysinfo={} netdiag={} memory={} process={} skills={} mcp={} web={} netrepair={} host={}   (toggle: /tools files|shell|sysinfo|netdiag|memory|process|skills|mcp|web|netrepair|host)",
                app.cfg.allow_files,
                app.cfg.allow_shell,
                app.cfg.allow_sysinfo,
                app.cfg.allow_netdiag,
                app.cfg.allow_memory,
                app.cfg.allow_process,
                app.cfg.allow_skills,
                app.cfg.allow_mcp,
                app.cfg.allow_web,
                app.cfg.allow_netrepair,
                app.cfg.unconfined_host
            ));
        }
        "/model" | "/models" if arg.is_empty() => open_picker(app),
        "/model" => {
            app.cfg.model = arg.to_string();
            app.note(format!(
                "model = {}",
                if arg.is_empty() { "(default)" } else { arg }
            ));
        }
        "/provider" => {
            app.cfg.provider = arg.to_string();
            app.note(format!(
                "provider = {}",
                if arg.is_empty() { "(default)" } else { arg }
            ));
        }
        "/baseurl" => {
            app.cfg.base_url = arg.to_string();
            app.note(format!("base-url = {arg}"));
        }
        "/shell" => {
            app.cfg.allow_shell = !app.cfg.allow_shell;
            app.note(format!(
                "shell {}",
                if !app.cfg.allow_shell {
                    "off"
                } else if app.cfg.unconfined_host {
                    "allowed (HOST UNCONFINED, asks)"
                } else {
                    "allowed (sandboxed)"
                }
            ));
        }
        "/host" => {
            app.cfg.unconfined_host = !app.cfg.unconfined_host;
            if app.cfg.unconfined_host {
                app.cfg.allow_shell = true;
                app.items.push(Item::Warn(
                    "UNCONFINED HOST MODE ON: shell commands run directly on the host (no bwrap). Every B4 host shell command will prompt for approval."
                        .into(),
                ));
            } else {
                app.note("unconfined host mode off (shell returns to bwrap sandbox)");
            }
        }
        "/skin" | "/skins" if arg.is_empty() => {
            let skins = Skin::all();
            let sel = skins
                .iter()
                .position(|s| s.name == app.skin.name)
                .unwrap_or(0);
            app.skin_pick = Some(SkinPick {
                skins,
                sel,
                orig: app.skin.clone(),
            });
        }
        "/skin" => match Skin::by_name(arg) {
            Some(s) => app.skin = s,
            None => app.note(format!("skins: {}", skin::NAMES.join(", "))),
        },
        "/verbose" => {
            app.cfg.verbose = !app.cfg.verbose;
            app.note(format!("verbose {}", app.cfg.verbose));
        }
        "/statusbar" | "/sb" => app.cfg.statusbar = !app.cfg.statusbar,
        "/history" => {
            let mut v: Vec<_> = std::fs::read_dir(state_dir().join("sessions"))
                .into_iter()
                .flatten()
                .flatten()
                .filter_map(|e| Some((e.metadata().ok()?.modified().ok()?, e.file_name())))
                .collect();
            v.sort();
            let names: Vec<String> = v
                .iter()
                .rev()
                .take(10)
                .map(|(_, n)| n.to_string_lossy().trim_end_matches(".json").to_string())
                .collect();
            app.note(if names.is_empty() {
                "no sessions".into()
            } else {
                names.join("\n")
            });
        }
        "/journal" => {
            let o = runner::capture(&app.cfg.bin, &["journal"]);
            app.note(o.trim_end().to_string());
        }
        "/doctor" => {
            let o = runner::capture(&app.cfg.bin, &["doctor"]);
            app.note(o.trim_end().to_string());
        }
        "/stop" => stop(app),
        "/quit" | "/exit" => app.quit = true,
        _ => app.note(format!("unknown command {cmd} — try /help")),
    }
}

fn ollama_base(app: &App) -> String {
    if app.cfg.provider == "ollama" && !app.cfg.base_url.is_empty() {
        app.cfg.base_url.clone()
    } else {
        ollama::default_base()
    }
}

fn open_picker(app: &mut App) {
    let base = ollama_base(app);
    match ollama::list_models(&base) {
        Ok(models) if models.is_empty() => app
            .items
            .push(Item::Warn("Ollama has no chat models".into())),
        Ok(models) => {
            let sel = models
                .iter()
                .position(|m| m.name == app.cfg.model)
                .unwrap_or(0);
            app.picker = Some(Picker::new(models, sel));
        }
        Err(e) => app.items.push(Item::Err(e)),
    }
}

/// Skin selector: moving the highlight previews the skin live; Esc restores.
fn skin_key(app: &mut App, k: KeyEvent) {
    let Some(p) = app.skin_pick.as_mut() else {
        return;
    };
    let n = p.skins.len();
    let ctrl = k.modifiers.contains(KeyModifiers::CONTROL);
    match k.code {
        KeyCode::Up | KeyCode::BackTab => p.sel = (p.sel + n - 1) % n,
        KeyCode::Down | KeyCode::Tab => p.sel = (p.sel + 1) % n,
        KeyCode::Char('p' | 'k') if ctrl => p.sel = (p.sel + n - 1) % n,
        KeyCode::Char('n' | 'j') if ctrl => p.sel = (p.sel + 1) % n,
        KeyCode::PageUp => p.sel = p.sel.saturating_sub(5),
        KeyCode::PageDown => p.sel = (p.sel + 5).min(n - 1),
        KeyCode::Home => p.sel = 0,
        KeyCode::End => p.sel = n - 1,
        KeyCode::Esc => {
            let orig = p.orig.clone();
            app.skin_pick = None;
            app.skin = orig;
            return;
        }
        KeyCode::Char('c') if ctrl => {
            let orig = p.orig.clone();
            app.skin_pick = None;
            app.skin = orig;
            return;
        }
        KeyCode::Enter => {
            let name = p.skins[p.sel].name;
            app.skin_pick = None;
            app.note(format!("skin = {name}"));
            return;
        }
        _ => {}
    }
    app.skin = p.skins[p.sel].clone();
}

fn pick_key(app: &mut App, k: KeyEvent) {
    let Some(p) = app.picker.as_mut() else { return };
    let n = p.visible().len();
    let ctrl = k.modifiers.contains(KeyModifiers::CONTROL);
    let alt = k.modifiers.contains(KeyModifiers::ALT);
    match k.code {
        KeyCode::Esc => app.picker = None,
        KeyCode::Char('c') if ctrl => app.picker = None,
        KeyCode::Up | KeyCode::BackTab => p.move_up(n),
        KeyCode::Down | KeyCode::Tab => p.move_down(n),
        KeyCode::Char('p' | 'k') if ctrl => p.move_up(n),
        KeyCode::Char('n' | 'j') if ctrl => p.move_down(n),
        KeyCode::PageUp => p.sel = p.sel.saturating_sub(10),
        KeyCode::PageDown if n > 0 => p.sel = (p.sel + 10).min(n - 1),
        KeyCode::Home => p.sel = 0,
        KeyCode::End if n > 0 => p.sel = n - 1,
        KeyCode::Char('u') if ctrl => {
            p.filter.clear();
            p.reset_filter_selection();
        }
        KeyCode::Backspace => {
            p.filter.pop();
            p.reset_filter_selection();
        }
        KeyCode::Char(c) if !ctrl && !alt => {
            p.filter.push(c);
            p.reset_filter_selection();
        }
        KeyCode::Enter => {
            let name = p.visible().get(p.sel).map(|m| m.name.clone());
            app.picker = None;
            if let Some(name) = name {
                let base = ollama_base(app);
                app.cfg.provider = "ollama".into();
                app.cfg.base_url = base.clone();
                app.cfg.model = name.clone();
                app.note(format!("model = {name} (ollama @ {base})"));
                match ollama::num_ctx(&base, &name) {
                    Some(n) => {
                        app.cfg.context_window = Some(n);
                        app.note(format!("context window = {n} tokens (the model's num_ctx)"));
                    }
                    None => app.note(
                        "context window unknown: using the harness default (32768). If your Ollama runs a \
                         smaller num_ctx it will truncate silently; set /ctx <n> to match.",
                    ),
                }
            }
        }
        _ => {}
    }
}

fn stop(app: &mut App) {
    if let Some(h) = &app.run {
        app.stopped = true;
        h.kill();
    } else {
        app.note("nothing running");
    }
}

fn submit(app: &mut App, tx: &Sender<Msg>) {
    let text = app.input.trim().to_string();
    if text.is_empty() {
        return;
    }
    app.history.push(text.clone());
    app.clear_input();
    app.scroll = 0;
    if text.starts_with('/') {
        run_command(app, &text, tx);
    } else if app.busy() {
        app.note("a task is running — wait for it or /stop");
        app.set_input(text);
    } else {
        app.items.push(Item::User(text.clone()));
        start_run(app, text, tx);
    }
}

fn on_key(app: &mut App, k: KeyEvent, tx: &Sender<Msg>) {
    if k.kind == KeyEventKind::Release {
        return;
    }
    if app.approval.is_some() {
        match k.code {
            KeyCode::Char('o') | KeyCode::Char('y') => app.answer_approval("once"),
            KeyCode::Char('s') => app.answer_approval("session"),
            KeyCode::Char('a') => app.answer_approval("always"),
            KeyCode::Char('d') | KeyCode::Char('n') | KeyCode::Esc => app.answer_approval("deny"),
            KeyCode::Char('c') if k.modifiers.contains(KeyModifiers::CONTROL) => {
                app.answer_approval("deny")
            }
            _ => {}
        }
        return;
    }
    if app.skin_pick.is_some() {
        return skin_key(app, k);
    }
    if app.picker.is_some() {
        return pick_key(app, k);
    }
    let ctrl = k.modifiers.contains(KeyModifiers::CONTROL);
    let alt = k
        .modifiers
        .intersects(KeyModifiers::ALT | KeyModifiers::SHIFT);
    if !matches!(k.code, KeyCode::Char('c')) || !ctrl {
        app.ctrl_c_at = None;
    }
    let sug = app.suggestions();
    match k.code {
        KeyCode::Char('c') if ctrl => {
            if !app.input.is_empty() {
                app.clear_input();
            } else if app.busy() {
                stop(app);
            } else if app
                .ctrl_c_at
                .is_some_and(|t| t.elapsed() < Duration::from_secs(2))
            {
                app.quit = true;
            } else {
                app.ctrl_c_at = Some(Instant::now());
                app.note("press Ctrl+C again to exit");
            }
        }
        KeyCode::Char('d') if ctrl => {
            if app.input.is_empty() {
                app.quit = true;
            } else {
                app.delete();
            }
        }
        KeyCode::F(2) => run_command(app, "/skin", tx),
        KeyCode::Char('j') if ctrl => app.insert('\n'),
        KeyCode::Char('u') if ctrl => app.clear_input(),
        KeyCode::Char('w') if ctrl => app.delete_word(),
        KeyCode::Char('a') if ctrl => app.cursor = 0,
        KeyCode::Char('e') if ctrl => app.cursor = app.input.chars().count(),
        KeyCode::Char(c) if !ctrl => app.insert(c),
        KeyCode::Enter if alt => app.insert('\n'),
        KeyCode::Enter => {
            if app.input.ends_with('\\') {
                app.backspace();
                app.insert('\n');
            } else if !sug.is_empty() && !sug.iter().any(|(c, _)| *c == app.input) {
                complete(app, &sug);
            } else {
                submit(app, tx);
            }
        }
        KeyCode::Tab if !sug.is_empty() => complete(app, &sug),
        KeyCode::Backspace => app.backspace(),
        KeyCode::Delete => app.delete(),
        KeyCode::Left => app.cursor = app.cursor.saturating_sub(1),
        KeyCode::Right => app.cursor = (app.cursor + 1).min(app.input.chars().count()),
        KeyCode::Home => app.cursor = 0,
        KeyCode::End => app.cursor = app.input.chars().count(),
        KeyCode::Up => {
            if !sug.is_empty() {
                app.sel = app.sel.saturating_sub(1);
            } else if !app.input.contains('\n') {
                app.history_prev();
            }
        }
        KeyCode::Down => {
            if !sug.is_empty() {
                app.sel = (app.sel + 1).min(sug.len() - 1);
            } else if !app.input.contains('\n') {
                app.history_next();
            }
        }
        KeyCode::PageUp => app.scroll += 10,
        KeyCode::PageDown => app.scroll = app.scroll.saturating_sub(10),
        _ => {}
    }
}

fn complete(app: &mut App, sug: &[(&'static str, &'static str)]) {
    let c = sug[app.sel.min(sug.len() - 1)].0;
    app.set_input(format!("{c} "));
    app.sel = 0;
}

fn run_loop(
    term: &mut ratatui::DefaultTerminal,
    app: &mut App,
    rx: Receiver<Msg>,
    tx: Sender<Msg>,
) -> std::io::Result<()> {
    while !app.quit {
        app.tick = app.tick.wrapping_add(1);
        term.draw(|f| ui::draw(f, app))?;
        if event::poll(Duration::from_millis(120))? {
            match event::read()? {
                Event::Key(k) => on_key(app, k, &tx),
                Event::Paste(s)
                    if app.approval.is_none()
                        && app.skin_pick.is_none()
                        && app.picker.is_none() =>
                {
                    s.chars()
                        .for_each(|c| app.insert(if c == '\r' { '\n' } else { c }))
                }
                _ => {}
            }
        }
        while let Ok(m) = rx.try_recv() {
            let was_bottom = app.scroll == 0;
            app.on_msg(m);
            if was_bottom {
                app.scroll = 0;
            }
        }
    }
    if let Some(h) = &app.run {
        h.kill();
    }
    Ok(())
}

fn main() {
    let ParsedArgs {
        mut cfg,
        skin: skin_name,
        explicit_shell,
        explicit_process,
    } = match parse_args() {
        Ok(v) => v,
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(2);
        }
    };
    let skin = Skin::by_name(&skin_name).unwrap_or_else(|| {
        eprintln!(
            "unknown skin {skin_name}; available: {}",
            skin::NAMES.join(", ")
        );
        std::process::exit(2);
    });
    let doctor = doctor_info(&cfg.bin);
    let mut sandbox_degraded = false;
    if !cfg.unconfined_host && !sandbox_available(&doctor) {
        if cfg.allow_shell && !explicit_shell {
            cfg.allow_shell = false;
            sandbox_degraded = true;
        }
        if cfg.allow_process && !explicit_process {
            cfg.allow_process = false;
            sandbox_degraded = true;
        }
    }
    let mut app = App::new(cfg, skin, doctor);
    if sandbox_degraded {
        app.items.push(Item::Warn(
            "sandbox unavailable — shell/process defaulted off (files, sysinfo, web still active). Run /doctor for details, or /host for approval-gated host shell."
                .into(),
        ));
    }
    if let Ok(cwd) = std::env::current_dir() {
        let home = std::env::var("HOME").ok().map(std::path::PathBuf::from);
        if cwd == std::path::Path::new("/") || home.as_deref() == Some(cwd.as_path()) {
            app.items.push(Item::Warn(format!(
                "current directory ({}) is blocked by the workspace guard; cd into a project directory before running tasks.",
                cwd.display()
            )));
        }
    }
    if app.cfg.allow_web && !state_dir().join("web.json").exists() && !runner::loopback_up(18888) {
        app.note("web search: no SearXNG found at 127.0.0.1:18888. Type /websetup to start one (needs docker; no account or key), or configure a backend in web.json.");
    }
    let (tx, rx) = mpsc::channel();
    let mut term = ratatui::init();
    let _ = crossterm::execute!(std::io::stdout(), crossterm::event::EnableBracketedPaste);
    let res = run_loop(&mut term, &mut app, rx, tx);
    let _ = crossterm::execute!(std::io::stdout(), crossterm::event::DisableBracketedPaste);
    ratatui::restore();
    if let Err(e) = res {
        eprintln!("error: {e}");
        std::process::exit(1);
    }
    println!("Goodbye! ☤");
    if !app.run_id.is_empty() {
        println!("Last run: {}", app.run_id);
    }
}

#[cfg(test)]
mod key_tests {
    use super::*;
    use crate::ollama::Model;
    use crossterm::event::KeyEventState;

    fn test_app_with_picker(names: &[&str]) -> App {
        let mut a = App::new(
            Config {
                bin: "malyutka".into(),
                provider: String::new(),
                model: String::new(),
                base_url: String::new(),
                allow_shell: false,
                allow_files: false,
                allow_sysinfo: false,
                allow_netdiag: false,
                allow_memory: false,
                allow_process: false,
                allow_skills: false,
                allow_mcp: false,
                allow_web: false,
                allow_netrepair: false,
                unconfined_host: false,
                personality: String::new(),
                context_window: None,
                compress_next: false,
                verbose: false,
                statusbar: true,
            },
            Skin::by_name("default").unwrap(),
            vec![],
        );
        let models = names
            .iter()
            .map(|n| Model {
                name: (*n).into(),
                params: "7B".into(),
                size_gb: 4.0,
            })
            .collect();
        a.picker = Some(Picker::new(models, 0));
        a
    }

    fn key(code: KeyCode, modifiers: KeyModifiers, kind: KeyEventKind) -> KeyEvent {
        KeyEvent {
            code,
            modifiers,
            kind,
            state: KeyEventState::NONE,
        }
    }

    #[test]
    fn model_picker_arrows_repeat_wrap_and_ctrl_nav() {
        let (tx, _rx) = mpsc::channel();
        let mut a = test_app_with_picker(&["a", "b", "c", "d"]);

        // Down press moves 0 -> 1
        on_key(
            &mut a,
            key(KeyCode::Down, KeyModifiers::NONE, KeyEventKind::Press),
            &tx,
        );
        assert_eq!(a.picker.as_ref().unwrap().sel, 1);

        // Down repeat moves 1 -> 2 (must not be dropped)
        on_key(
            &mut a,
            key(KeyCode::Down, KeyModifiers::NONE, KeyEventKind::Repeat),
            &tx,
        );
        assert_eq!(a.picker.as_ref().unwrap().sel, 2);

        // Release is ignored
        on_key(
            &mut a,
            key(KeyCode::Down, KeyModifiers::NONE, KeyEventKind::Release),
            &tx,
        );
        assert_eq!(a.picker.as_ref().unwrap().sel, 2);

        // End jumps to last, Down wraps to 0, Up wraps to last
        on_key(
            &mut a,
            key(KeyCode::End, KeyModifiers::NONE, KeyEventKind::Press),
            &tx,
        );
        assert_eq!(a.picker.as_ref().unwrap().sel, 3);
        on_key(
            &mut a,
            key(KeyCode::Down, KeyModifiers::NONE, KeyEventKind::Press),
            &tx,
        );
        assert_eq!(a.picker.as_ref().unwrap().sel, 0);
        on_key(
            &mut a,
            key(KeyCode::Up, KeyModifiers::NONE, KeyEventKind::Press),
            &tx,
        );
        assert_eq!(a.picker.as_ref().unwrap().sel, 3);
        on_key(
            &mut a,
            key(KeyCode::Home, KeyModifiers::NONE, KeyEventKind::Press),
            &tx,
        );
        assert_eq!(a.picker.as_ref().unwrap().sel, 0);

        // Ctrl+N / Ctrl+P navigate without polluting filter
        on_key(
            &mut a,
            key(
                KeyCode::Char('n'),
                KeyModifiers::CONTROL,
                KeyEventKind::Press,
            ),
            &tx,
        );
        assert_eq!(a.picker.as_ref().unwrap().sel, 1);
        assert!(a.picker.as_ref().unwrap().filter.is_empty());
        on_key(
            &mut a,
            key(
                KeyCode::Char('p'),
                KeyModifiers::CONTROL,
                KeyEventKind::Press,
            ),
            &tx,
        );
        assert_eq!(a.picker.as_ref().unwrap().sel, 0);
        assert!(a.picker.as_ref().unwrap().filter.is_empty());

        // Plain char filters, Ctrl+U clears
        on_key(
            &mut a,
            key(KeyCode::Char('c'), KeyModifiers::NONE, KeyEventKind::Press),
            &tx,
        );
        assert_eq!(a.picker.as_ref().unwrap().filter, "c");
        assert_eq!(a.picker.as_ref().unwrap().visible().len(), 1);
        on_key(
            &mut a,
            key(
                KeyCode::Char('u'),
                KeyModifiers::CONTROL,
                KeyEventKind::Press,
            ),
            &tx,
        );
        assert!(a.picker.as_ref().unwrap().filter.is_empty());
        assert_eq!(a.picker.as_ref().unwrap().visible().len(), 4);

        // Esc closes picker
        on_key(
            &mut a,
            key(KeyCode::Esc, KeyModifiers::NONE, KeyEventKind::Press),
            &tx,
        );
        assert!(a.picker.is_none());
    }

    #[test]
    fn default_args_enable_core_capabilities_and_opt_outs_work() {
        let parsed = parse_args_from(Vec::<String>::new()).unwrap();
        assert!(parsed.cfg.allow_shell);
        assert!(parsed.cfg.allow_files);
        assert!(parsed.cfg.allow_sysinfo);
        assert!(parsed.cfg.allow_netdiag);
        assert!(parsed.cfg.allow_memory);
        assert!(parsed.cfg.allow_process);
        assert!(parsed.cfg.allow_skills);
        assert!(parsed.cfg.allow_web);
        assert!(!parsed.cfg.unconfined_host);
        assert!(!parsed.explicit_shell);

        let off = parse_args_from(vec![
            "--no-shell".into(),
            "--no-files".into(),
            "--no-sysinfo".into(),
            "--no-netdiag".into(),
            "--no-memory".into(),
            "--no-process".into(),
            "--no-skills".into(),
            "--no-web".into(),
            "--no-netrepair".into(),
        ])
        .unwrap();
        assert!(!off.cfg.allow_shell);
        assert!(!off.cfg.allow_files);
        assert!(!off.cfg.allow_sysinfo);
        assert!(!off.cfg.allow_netdiag);
        assert!(!off.cfg.allow_memory);
        assert!(!off.cfg.allow_process);
        assert!(!off.cfg.allow_skills);
        assert!(!off.cfg.allow_web);
        assert!(!off.cfg.allow_netrepair);
        assert!(off.explicit_shell);

        let host = parse_args_from(vec!["--unconfined-host".into()]).unwrap();
        assert!(host.cfg.unconfined_host);
        assert!(host.cfg.allow_shell);
        assert!(host.explicit_shell);
    }

    #[test]
    fn host_command_toggles_unconfined_mode_with_warning() {
        let (tx, _rx) = mpsc::channel();
        let mut a = test_app_with_picker(&[]);
        a.picker = None;
        run_command(&mut a, "/host", &tx);
        assert!(a.cfg.unconfined_host);
        assert!(a.cfg.allow_shell);
        assert!(matches!(a.items.last(), Some(Item::Warn(w)) if w.contains("UNCONFINED HOST MODE ON")));
        run_command(&mut a, "/host", &tx);
        assert!(!a.cfg.unconfined_host);
    }
}
