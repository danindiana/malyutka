//! Minimal Ollama client: lists local models via GET /api/tags (plain HTTP, no extra deps).
use serde_json::Value;
use std::io::{Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::time::Duration;

#[derive(Debug, Clone, PartialEq)]
pub struct Model {
    pub name: String,
    pub params: String,
    pub size_gb: f64,
}

pub fn default_base() -> String {
    match std::env::var("OLLAMA_HOST") {
        Ok(h) if h.starts_with("http") => h,
        Ok(h) if !h.is_empty() => format!("http://{h}"),
        _ => "http://127.0.0.1:11434".to_string(),
    }
}

pub fn parse_tags(body: &str) -> Result<Vec<Model>, String> {
    let v: Value = serde_json::from_str(body).map_err(|e| format!("bad response: {e}"))?;
    let arr = v
        .get("models")
        .and_then(Value::as_array)
        .ok_or("no 'models' in response")?;
    let mut out: Vec<Model> = arr
        .iter()
        .filter_map(|m| {
            let name = m.get("name")?.as_str()?.to_string();
            if name.contains("embed") {
                return None; // embedding models cannot chat
            }
            Some(Model {
                params: m["details"]["parameter_size"]
                    .as_str()
                    .unwrap_or("")
                    .to_string(),
                size_gb: m.get("size").and_then(Value::as_f64).unwrap_or(0.0) / 1e9,
                name,
            })
        })
        .collect();
    out.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(out)
}

const MAX_RESPONSE_BYTES: u64 = 4 * 1024 * 1024;

fn host_port(base: &str) -> Result<(String, u16), String> {
    let rest = base
        .strip_prefix("http://")
        .ok_or("only http:// base URLs are supported")?;
    let hp = rest.split('/').next().unwrap_or("");
    let (host, port) = match hp.rsplit_once(':') {
        Some((h, p)) => (h, p.parse().map_err(|_| "bad port")?),
        None => (hp, 80),
    };
    if host.is_empty()
        || host
            .bytes()
            .any(|b| b <= 0x20 || b == 0x7f || matches!(b, b'@' | b'\\' | b'/'))
    {
        return Err("invalid host".into());
    }
    Ok((host.to_string(), port))
}

/// `num_ctx` from the `parameters` text of an `/api/show` response, if the model sets one.
pub fn parse_num_ctx(body: &str) -> Option<u64> {
    let v: Value = serde_json::from_str(body).ok()?;
    let params = v.get("parameters")?.as_str()?;
    for line in params.lines() {
        let mut it = line.split_whitespace();
        if it.next() == Some("num_ctx") {
            return it.next()?.parse().ok();
        }
    }
    None
}

fn is_http_200(head: &str) -> bool {
    let line = head.lines().next().unwrap_or("");
    line.starts_with("HTTP/1.0 200") || line.starts_with("HTTP/1.1 200")
}

fn http(base: &str, req: &str) -> Result<String, String> {
    let (host, port) = host_port(base)?;
    let addr = (host.as_str(), port)
        .to_socket_addrs()
        .map_err(|e| e.to_string())?
        .next()
        .ok_or("cannot resolve host")?;
    let mut s =
        TcpStream::connect_timeout(&addr, Duration::from_secs(2)).map_err(|e| e.to_string())?;
    s.set_read_timeout(Some(Duration::from_secs(5))).ok();
    s.set_write_timeout(Some(Duration::from_secs(2))).ok();
    s.write_all(req.as_bytes()).map_err(|e| e.to_string())?;
    let mut raw = String::new();
    s.take(MAX_RESPONSE_BYTES)
        .read_to_string(&mut raw)
        .map_err(|e| e.to_string())?;
    let (head, body) = raw
        .split_once("\r\n\r\n")
        .ok_or("malformed HTTP response")?;
    if !is_http_200(head) {
        return Err(head.lines().next().unwrap_or("").to_string());
    }
    Ok(body.to_string())
}

/// The model's configured `num_ctx`, when its Modelfile sets one.
pub fn num_ctx(base: &str, model: &str) -> Option<u64> {
    let (host, _) = host_port(base).ok()?;
    let payload = serde_json::json!({ "name": model }).to_string();
    let req = format!(
        "POST /api/show HTTP/1.0\r\nHost: {host}\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{payload}",
        payload.len()
    );
    parse_num_ctx(&http(base, &req).ok()?)
}

pub fn list_models(base: &str) -> Result<Vec<Model>, String> {
    let (host, port) = host_port(base)?;
    let addr = (host.as_str(), port)
        .to_socket_addrs()
        .map_err(|e| e.to_string())?
        .next()
        .ok_or("cannot resolve host")?;
    let mut s = TcpStream::connect_timeout(&addr, Duration::from_secs(2))
        .map_err(|e| format!("cannot reach Ollama at {base}: {e}"))?;
    s.set_read_timeout(Some(Duration::from_secs(5))).ok();
    s.set_write_timeout(Some(Duration::from_secs(2))).ok();
    write!(
        s,
        "GET /api/tags HTTP/1.0\r\nHost: {host}\r\nAccept: application/json\r\n\r\n"
    )
    .map_err(|e| e.to_string())?;
    let mut raw = String::new();
    s.take(MAX_RESPONSE_BYTES)
        .read_to_string(&mut raw)
        .map_err(|e| e.to_string())?;
    let (head, body) = raw
        .split_once("\r\n\r\n")
        .ok_or("malformed HTTP response")?;
    if !is_http_200(head) {
        return Err(format!(
            "Ollama replied: {}",
            head.lines().next().unwrap_or("")
        ));
    }
    parse_tags(body)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_and_filters_embeddings() {
        let body = r#"{"models":[
          {"name":"b:1","size":2000000000,"details":{"parameter_size":"8B"}},
          {"name":"nomic-embed-text:latest","size":1,"details":{}},
          {"name":"a:2","size":5000000000,"details":{"parameter_size":"27B"}}]}"#;
        let m = parse_tags(body).unwrap();
        assert_eq!(
            m.iter().map(|m| m.name.as_str()).collect::<Vec<_>>(),
            ["a:2", "b:1"]
        );
        assert_eq!(m[0].params, "27B");
        assert!((m[1].size_gb - 2.0).abs() < 1e-9);
    }

    #[test]
    fn rejects_garbage() {
        assert!(parse_tags("nope").is_err());
        assert!(parse_tags("{}").is_err());
    }

    #[test]
    fn num_ctx_comes_from_the_parameters_text() {
        let body = r#"{"parameters":"temperature 0.7\nnum_ctx                        131072\nstop \"<|im_end|>\""}"#;
        assert_eq!(parse_num_ctx(body), Some(131072));
        assert_eq!(parse_num_ctx(r#"{"parameters":"temperature 1"}"#), None);
        assert_eq!(parse_num_ctx(r#"{"parameters":"num_ctx lots"}"#), None);
        assert_eq!(parse_num_ctx("nope"), None);
        assert_eq!(parse_num_ctx("{}"), None);
    }

    #[test]
    fn host_parsing() {
        assert_eq!(
            host_port("http://127.0.0.1:11434").unwrap(),
            ("127.0.0.1".into(), 11434)
        );
        assert!(host_port("https://x").is_err());
        assert!(host_port("http://").is_err());
        assert!(host_port("http://127.0.0.1\r\nX-Injected: 1:11434").is_err());
        assert!(host_port("http://user@127.0.0.1:11434").is_err());
        assert!(is_http_200("HTTP/1.1 200 OK\r\nContent-Length: 5"));
        assert!(!is_http_200(
            "HTTP/1.1 404 Not Found\r\nContent-Length: 200"
        ));
    }
}
