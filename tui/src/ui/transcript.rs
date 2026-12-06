use crate::app::{App, Item};
use ratatui::style::{Color, Modifier, Style};
use ratatui::text::{Line, Span};

/// Neutralises terminal control characters (ESC, C0/C1, DEL) and Unicode BiDi
/// override/isolate controls so untrusted text cannot spoof UI or modal prompts.
pub fn sanitize(s: &str, keep_newlines: bool) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        if c == '\n' && keep_newlines {
            out.push('\n');
        } else if c == '\t' {
            out.push(' ');
        } else if c.is_control()
            || matches!(
                c,
                '\u{200E}' | '\u{200F}' | '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}'
            )
        {
            out.push_str(&format!("\\u{{{:x}}}", c as u32));
        } else {
            out.push(c);
        }
    }
    out
}

pub fn trunc(s: &str, n: usize) -> String {
    let clean = sanitize(s, false);
    if clean.chars().count() <= n {
        clean
    } else {
        let mut t: String = clean.chars().take(n.saturating_sub(3)).collect();
        t.push_str("...");
        t
    }
}

pub fn wrap(text: &str, width: usize) -> Vec<String> {
    let clean = sanitize(text, true);
    let width = width.max(8);
    let mut out = vec![];
    for para in clean.split('\n') {
        let mut cur = String::new();
        for word in para.split(' ') {
            let mut word = word.to_string();
            while word.chars().count() > width {
                if !cur.is_empty() {
                    out.push(std::mem::take(&mut cur));
                }
                out.push(word.chars().take(width).collect());
                word = word.chars().skip(width).collect();
            }
            let need = cur.chars().count() + word.chars().count() + usize::from(!cur.is_empty());
            if need > width && !cur.is_empty() {
                out.push(std::mem::take(&mut cur));
            }
            if !cur.is_empty() {
                cur.push(' ');
            }
            cur.push_str(&word);
        }
        out.push(cur);
    }
    out
}

fn glyph(c: char) -> [&'static str; 5] {
    match c {
        'M' => ["█   █", "██ ██", "█ █ █", "█   █", "█   █"],
        'A' => [" ███ ", "█   █", "█████", "█   █", "█   █"],
        'L' => ["█    ", "█    ", "█    ", "█    ", "█████"],
        'Y' => ["█   █", " █ █ ", "  █  ", "  █  ", "  █  "],
        'U' => ["█   █", "█   █", "█   █", "█   █", " ███ "],
        'T' => ["█████", "  █  ", "  █  ", "  █  ", "  █  "],
        'K' => ["█   █", "█  █ ", "███  ", "█  █ ", "█   █"],
        _ => ["     "; 5],
    }
}

fn logo() -> Vec<String> {
    let mut rows = vec![String::new(); 5];
    for c in "MALYUTKA".chars() {
        for (i, g) in glyph(c).iter().enumerate() {
            rows[i].push_str(g);
            rows[i].push(' ');
        }
    }
    rows
}

pub fn banner(app: &App, width: usize) -> Vec<Line<'static>> {
    let s = &app.skin;
    let w = width.clamp(40, 100);
    let bd = Style::default().fg(s.border);
    let mut out: Vec<Line> = vec![];
    if width >= 95 {
        let grad = [
            s.title,
            s.accent,
            Color::Rgb(0xe0, 0xa0, 0x20),
            Color::Rgb(0xd8, 0x90, 0x28),
            s.border,
        ];
        for (i, r) in logo().into_iter().enumerate() {
            out.push(Line::from(Span::styled(r, Style::default().fg(grad[i]))));
        }
    }
    let title = format!(" MALYUTKA // 9M14 v{} ", env!("CARGO_PKG_VERSION"));
    let fill = w.saturating_sub(title.chars().count() + 3);
    out.push(Line::from(vec![
        Span::styled("╭─", bd),
        Span::styled(
            title,
            Style::default().fg(s.title).add_modifier(Modifier::BOLD),
        ),
        Span::styled(format!("{}╮", "─".repeat(fill)), bd),
    ]));
    let mut row = |k: &str, v: String| {
        let body = format!(" {:<9}{}", k, trunc(&v, w.saturating_sub(14)));
        let pad = w.saturating_sub(body.chars().count() + 2);
        out.push(Line::from(vec![
            Span::styled("│", bd),
            Span::styled(format!(" {:<9}", k), Style::default().fg(s.dim)),
            Span::styled(trunc(&v, w.saturating_sub(14)), Style::default().fg(s.text)),
            Span::raw(" ".repeat(pad)),
            Span::styled("│", bd),
        ]));
    };
    let or = |v: &str| {
        if v.is_empty() {
            "(config/env default)".to_string()
        } else {
            v.to_string()
        }
    };
    row("PROVIDER", or(&app.cfg.provider));
    row("MODEL", or(&app.cfg.model));
    row(
        "SHELL",
        if !app.cfg.allow_shell {
            "off".into()
        } else if app.cfg.unconfined_host {
            "HOST (UNCONFINED, asks)".into()
        } else {
            "allowed (sandboxed)".into()
        },
    );
    let mut enabled_tools = vec![];
    for (on, name) in [
        (app.cfg.allow_files, "files"),
        (app.cfg.allow_sysinfo, "sysinfo"),
        (app.cfg.allow_netdiag, "netdiag"),
        (app.cfg.allow_process, "process"),
        (app.cfg.allow_memory, "memory"),
        (app.cfg.allow_skills, "skills"),
        (app.cfg.allow_web, "web"),
        (app.cfg.allow_netrepair, "netrepair"),
        (app.cfg.allow_mcp, "mcp"),
    ] {
        if on {
            enabled_tools.push(name);
        }
    }
    row(
        "TOOLS",
        if enabled_tools.is_empty() {
            "echo only".into()
        } else {
            enabled_tools.join(" · ")
        },
    );
    for (k, v) in &app.doctor {
        row(&k.to_uppercase(), v.clone());
    }
    row("SKIN", app.skin.name.to_string());
    out.push(Line::from(Span::styled(
        format!("╰{}╯", "─".repeat(w.saturating_sub(2))),
        bd,
    )));
    out.push(Line::from(Span::styled(
        "  Type a task, or /help for commands. Guidance is gated: capability · journal · policy · sandbox.",
        Style::default().fg(s.dim),
    )));
    out.push(Line::raw(""));
    out
}

fn tool_emoji(name: &str) -> &'static str {
    match name {
        "shell" => "💻",
        "echo" => "💬",
        "list_files" => "📂",
        "read_file" => "📖",
        "write_file" => "📝",
        "patch" => "🔧",
        "search_files" => "🔎",
        "todo" => "📋",
        "sysinfo" => "🖥️",
        "net_diag" => "📡",
        "net_repair" => "🩺",
        "memory" => "🧠",
        "skills_list" | "skill_view" | "skill_save" => "📚",
        "web_fetch" | "web_search" => "🌐",
        "process" => "⚙️",
        n if n.starts_with("mcp_") => "🔌",
        _ => "⚡",
    }
}

/// Hermes-style diff block: removed lines white on dark red, added lines white on
/// dark green, headers and context dim. Capped so one patch cannot flood the view.
pub fn preview_lines(preview: &str, width: usize, s: &crate::skin::Skin) -> Vec<Line<'static>> {
    let mut out = vec![];
    for l in preview.lines().take(14) {
        let body = trunc(l, width.saturating_sub(6));
        let style = if l.starts_with("- ") {
            Style::default()
                .fg(Color::White)
                .bg(Color::Rgb(0x78, 0x14, 0x14))
        } else if l.starts_with("+ ") {
            Style::default()
                .fg(Color::White)
                .bg(Color::Rgb(0x14, 0x5A, 0x14))
        } else if l.starts_with("---") {
            Style::default().fg(s.title)
        } else {
            Style::default().fg(s.dim)
        };
        out.push(Line::from(vec![
            Span::raw("    "),
            Span::styled(body, style),
        ]));
    }
    if preview.lines().count() > 14 {
        out.push(Line::from(Span::styled(
            "    …",
            Style::default().fg(s.dim),
        )));
    }
    out
}

pub fn build(app: &App, width: usize) -> Vec<Line<'static>> {
    let s = &app.skin;
    let mut out = banner(app, width);
    let body_w = width.saturating_sub(4);
    for it in &app.items {
        match it {
            Item::User(t) => {
                for (i, l) in wrap(t, body_w).into_iter().enumerate() {
                    let sym = if i == 0 {
                        format!("{} ", s.prompt_symbol)
                    } else {
                        "  ".into()
                    };
                    out.push(Line::from(vec![
                        Span::styled(
                            sym,
                            Style::default().fg(s.accent).add_modifier(Modifier::BOLD),
                        ),
                        Span::styled(
                            l,
                            Style::default().fg(s.prompt).add_modifier(Modifier::BOLD),
                        ),
                    ]));
                }
                out.push(Line::raw(""));
            }
            Item::Agent(t) => {
                let label = s.label;
                let fill = width.saturating_sub(label.chars().count() + 2);
                out.push(Line::from(vec![
                    Span::styled("─", Style::default().fg(s.title)),
                    Span::styled(
                        label,
                        Style::default().fg(s.title).add_modifier(Modifier::BOLD),
                    ),
                    Span::styled("─".repeat(fill), Style::default().fg(s.title)),
                ]));
                for l in wrap(t, body_w) {
                    out.push(Line::from(Span::styled(
                        format!("  {l}"),
                        Style::default().fg(s.text),
                    )));
                }
                out.push(Line::raw(""));
            }
            Item::Tool {
                name,
                args,
                verdict,
                result,
                ok,
                secs,
                preview,
                ..
            } => {
                let (vtxt, vcol) = match verdict.as_deref() {
                    Some("ALLOW") => ("ALLOW", s.ok),
                    Some("DENY") => ("DENY", s.error),
                    Some("ASK") => ("ASK", s.warn),
                    _ => ("…", s.dim),
                };
                let tail = match (result, secs) {
                    (Some(r), Some(t)) => format!("  {r} {t:.1}s"),
                    _ => String::new(),
                };
                let head = format!("{} {} {:<12} ", s.tool_prefix, tool_emoji(name), name);
                let room = width.saturating_sub(head.chars().count() + tail.chars().count() + 9);
                let tail_col = match ok {
                    Some(true) => s.ok,
                    Some(false) => s.error,
                    None => s.dim,
                };
                out.push(Line::from(vec![
                    Span::styled(head, Style::default().fg(s.dim)),
                    Span::styled(trunc(args, room), Style::default().fg(s.text)),
                    Span::styled(format!(" [{vtxt}]"), Style::default().fg(vcol)),
                    Span::styled(tail, Style::default().fg(tail_col)),
                ]));
                out.extend(preview_lines(preview, width, s));
            }
            Item::Todo(list) => {
                for (st, text) in list {
                    let (mark, col) = match st.as_str() {
                        "done" => ("☑", s.ok),
                        "in_progress" => ("◐", s.accent),
                        _ => ("☐", s.dim),
                    };
                    out.push(Line::from(vec![
                        Span::styled(format!("  {mark} "), Style::default().fg(col)),
                        Span::styled(
                            trunc(text, body_w.saturating_sub(4)),
                            Style::default().fg(s.text),
                        ),
                    ]));
                }
            }
            Item::Note(t) => {
                for l in wrap(t, body_w) {
                    out.push(Line::from(Span::styled(
                        format!("  {l}"),
                        Style::default().fg(s.dim),
                    )));
                }
            }
            Item::Warn(t) => {
                for (i, l) in wrap(t, body_w).into_iter().enumerate() {
                    let p = if i == 0 { "⚠ " } else { "  " };
                    out.push(Line::from(Span::styled(
                        format!("{p}{l}"),
                        Style::default().fg(s.warn),
                    )));
                }
            }
            Item::Err(t) => {
                for (i, l) in wrap(t, body_w).into_iter().enumerate() {
                    let p = if i == 0 { "✗ " } else { "  " };
                    out.push(Line::from(Span::styled(
                        format!("{p}{l}"),
                        Style::default().fg(s.error),
                    )));
                }
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn wraps_and_truncates() {
        assert_eq!(wrap("aaa bbb ccc", 7), vec!["aaa bbb", "ccc"]);
        assert_eq!(wrap("a\n\nb", 10), vec!["a", "", "b"]);
        assert_eq!(wrap("abcdefghijkl", 8).len(), 2);
        assert_eq!(trunc("abcdefghij", 6), "abc...");
        assert_eq!(trunc("abc", 6), "abc");
    }
    #[test]
    fn logo_is_five_rows() {
        assert_eq!(logo().len(), 5);
    }
    #[test]
    fn sanitizes_escape_and_bidi_controls() {
        let evil = "ok\x1b[2K\rspoof\u{202e}txt";
        let clean = sanitize(evil, false);
        assert!(!clean.contains('\x1b'));
        assert!(!clean.contains('\r'));
        assert!(!clean.contains('\u{202e}'));
        assert!(clean.contains("ok"));
        assert!(clean.contains("spoof"));
    }
}
