//! Pages that a model or a tool server wrote. Each is shown in a frame inside a frame: the outer one is ours and
//! says where the inner one may go, the inner one holds the page and can reach neither the app nor the network.

use crate::desk;
use crate::require_trusted;
use rand::Rng;
use std::collections::HashMap;
use std::sync::Mutex;
use tauri::http::{header, HeaderValue, Request, Response, StatusCode};
use tauri::{Manager, State, UriSchemeContext, UriSchemeResponder, WebviewWindow, Wry};

pub const SCHEME: &str = "hg-sandbox";
/// The largest page, with room for what is put around a drawing.
const LARGEST: usize = 256 * 1024 + 1024;
/// More than the conversation shows at once.
const MOST_PAGES: usize = 16;
#[cfg(windows)]
const PLACE: &str = "http://hg-sandbox.localhost";
#[cfg(not(windows))]
const PLACE: &str = "hg-sandbox://localhost";

/// What a page may do. A page can only ask for less.
const RULES: [(&str, &[&str]); 7] = [
    ("default-src", &["'none'"]),
    ("script-src", &["'unsafe-inline'"]),
    ("style-src", &["'unsafe-inline'"]),
    ("img-src", &["data:", "blob:"]),
    ("font-src", &["data:"]),
    ("base-uri", &["'none'"]),
    ("form-action", &["'none'"]),
];
const LONGEST_RULES: usize = 2048;

const FRAME: &str = include_str!("sandbox/frame.html");
const BRIDGE: &str = include_str!("sandbox/bridge.js");

struct Page {
    id: String,
    html: String,
    rules: String,
}

/// The pages of each window, the oldest first.
#[derive(Default)]
pub struct SandboxState(Mutex<HashMap<String, Vec<Page>>>);

impl SandboxState {
    fn put(&self, window: &str, html: String, rules: Option<&str>) -> Result<String, String> {
        if html.len() > LARGEST {
            return Err("Preview exceeds the 256 KB limit.".to_string());
        }
        let id = format!("{:032x}", rand::rng().random::<u128>());
        let mut windows = self.0.lock().unwrap();
        let pages = windows.entry(window.to_string()).or_default();
        if pages.len() >= MOST_PAGES {
            pages.remove(0);
        }
        pages.push(Page { id: id.clone(), html: with_bridge(&html), rules: tightened(rules) });
        Ok(id)
    }

    fn drop_page(&self, window: &str, id: &str) {
        if let Some(pages) = self.0.lock().unwrap().get_mut(window) {
            pages.retain(|page| page.id != id);
        }
    }

    pub fn forget(&self, window: &str) {
        self.0.lock().unwrap().remove(window);
    }

    /// The outer frame is at `/<id>`, the page itself at `/<id>/page`.
    fn find(&self, window: &str, path: &str) -> Option<(String, String)> {
        let (id, is_page) = match path.trim_start_matches('/').split_once('/') {
            Some((id, "page")) => (id, true),
            None => (path.trim_start_matches('/'), false),
            _ => return None,
        };
        let windows = self.0.lock().unwrap();
        let page = windows.get(window)?.iter().find(|page| page.id == id)?;
        Some(if is_page {
            (page.html.clone(), format!("{}; webrtc 'block'", page.rules))
        } else {
            let own = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'";
            (FRAME.to_string(), format!("{own}; frame-src {PLACE}"))
        })
    }
}

/// The rules of a page after what it asked for itself. Whatever cannot be read, or would allow more, is left out.
fn tightened(asked: Option<&str>) -> String {
    let asked = asked.filter(|text| text.len() <= LONGEST_RULES && !text.contains(|c: char| c.is_control() || matches!(c, ',' | '"' | '<' | '>')));
    let mut own: HashMap<&str, Vec<&str>> = RULES.iter().map(|(name, all)| (*name, all.to_vec())).collect();
    let lowered = asked.unwrap_or_default().to_ascii_lowercase();
    for part in lowered.split(';') {
        let mut words = part.split_ascii_whitespace();
        let Some((name, allowed)) = words.next().and_then(|name| RULES.iter().find(|(known, _)| *known == name)) else { continue };
        let words: Vec<&str> = words.collect();
        let is_none = words == ["'none'"];
        if words.is_empty() || !is_none && words.iter().any(|word| !allowed.contains(word)) {
            continue;
        }
        if let Some(kept) = own.get_mut(name) {
            kept.retain(|word| words.contains(word));
        }
    }
    let line = |(name, _): &(&str, &[&str])| {
        let kept = own.get(name).filter(|kept| !kept.is_empty()).map_or_else(|| "'none'".to_string(), |kept| kept.join(" "));
        format!("{name} {kept}")
    };
    RULES.iter().map(line).collect::<Vec<_>>().join("; ")
}

/// Ours runs before everything in the page. It stands behind a doctype, without which the page would look different.
fn with_bridge(html: &str) -> String {
    let html = html.trim_start_matches('\u{feff}');
    let start = html.len() - html.trim_start().len();
    let is_doctype = html[start..].get(..9).is_some_and(|word| word.eq_ignore_ascii_case("<!doctype"));
    let at = if is_doctype { html[start..].find('>').map_or(0, |end| start + end + 1) } else { 0 };
    format!("{}<script>{BRIDGE}</script>{}", &html[..at], &html[at..])
}

pub fn answer(context: UriSchemeContext<'_, Wry>, request: Request<Vec<u8>>, responder: UriSchemeResponder) {
    let window = context.webview_label();
    let found = if desk::is_own_label(window) { context.app_handle().state::<SandboxState>().find(window, request.uri().path()) } else { None };
    responder.respond(reply(found));
}

fn reply(found: Option<(String, String)>) -> Response<Vec<u8>> {
    let is_there = found.is_some();
    let (html, rules) = found.unwrap_or_else(|| (String::new(), "default-src 'none'".to_string()));
    let mut response = Response::new(html.into_bytes());
    *response.status_mut() = if is_there { StatusCode::OK } else { StatusCode::FORBIDDEN };
    let headers = response.headers_mut();
    for (name, value) in [
        (header::CONTENT_TYPE, if is_there { "text/html; charset=utf-8" } else { "text/plain" }),
        (header::CACHE_CONTROL, "no-store"),
        (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
        (header::REFERRER_POLICY, "no-referrer"),
        (header::X_DNS_PREFETCH_CONTROL, "off"),
    ] {
        headers.insert(name, HeaderValue::from_static(value));
    }
    headers.insert(header::CONTENT_SECURITY_POLICY, HeaderValue::from_str(&rules).unwrap_or(HeaderValue::from_static("default-src 'none'")));
    response
}

#[derive(serde::Serialize)]
pub struct Put {
    id: String,
    address: String,
}

/// Keeps a page for the window that asks, and says where its frame finds it.
#[tauri::command]
pub fn sandbox_put(window: WebviewWindow, html: String, rules: Option<String>, state: State<'_, SandboxState>) -> Result<Put, String> {
    require_trusted(&window)?;
    let id = state.put(window.label(), html, rules.as_deref())?;
    let address = format!("{PLACE}/{id}");
    Ok(Put { id, address })
}

#[tauri::command]
pub fn sandbox_drop(window: WebviewWindow, id: String, state: State<'_, SandboxState>) -> Result<(), String> {
    require_trusted(&window)?;
    state.drop_page(window.label(), &id);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const USUAL: &str = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; base-uri 'none'; form-action 'none'";

    #[test]
    fn a_page_can_only_ask_for_less() {
        assert_eq!(tightened(None), USUAL);
        assert_eq!(tightened(Some(USUAL)), USUAL);
        assert_eq!(tightened(Some("script-src *; connect-src https://example.com; img-src https: data:")), USUAL);
        assert_eq!(tightened(Some("script-src 'none' 'unsafe-inline'; style-src")), USUAL);
        assert_eq!(tightened(Some("img-src data:; img-src blob:")), USUAL.replace("data: blob:", "'none'"));
        assert_eq!(tightened(Some("SCRIPT-SRC 'none'; img-src blob:")), USUAL.replacen("script-src 'unsafe-inline'", "script-src 'none'", 1).replace("data: blob:", "blob:"));
        for refused in ["img-src data:, script-src *", "img-src \"data:\"", "img-src data:\r\nX-Other: 1", &"img-src data:;".repeat(200)] {
            assert_eq!(tightened(Some(refused)), USUAL, "{refused}");
        }
    }

    #[test]
    fn only_the_window_that_put_a_page_finds_it() {
        let state = SandboxState::default();
        let id = state.put("main", "<p>Hi</p>".into(), None).unwrap();
        let (outer, outer_rules) = state.find("main", &format!("/{id}")).unwrap();
        assert!(!outer.contains("<p>Hi</p>") && outer_rules.ends_with(&format!("frame-src {PLACE}")));
        let (page, rules) = state.find("main", &format!("/{id}/page")).unwrap();
        assert!(page.ends_with("</script><p>Hi</p>") && rules.starts_with(USUAL));
        assert!(state.find("session-1", &format!("/{id}/page")).is_none());
        for path in ["/", "", "/page", &format!("/{id}/other"), &format!("/{id}/page/more"), &format!("//{id}/")] {
            assert!(state.find("main", path).is_none(), "{path}");
        }
        state.drop_page("main", &id);
        assert!(state.find("main", &format!("/{id}")).is_none());
    }

    #[test]
    fn it_keeps_few_and_no_large_pages() {
        let state = SandboxState::default();
        assert!(state.put("main", "x".repeat(LARGEST + 1), None).is_err());
        let ids: Vec<String> = (0..=MOST_PAGES).map(|_| state.put("main", String::new(), None).unwrap()).collect();
        assert!(state.find("main", &ids[0]).is_none() && state.find("main", &ids[MOST_PAGES]).is_some());
        state.forget("main");
        assert!(state.find("main", &ids[MOST_PAGES]).is_none());
    }

    #[test]
    fn the_bridge_comes_first_and_the_doctype_stays() {
        assert!(with_bridge("<html>").starts_with("<script>"));
        assert!(with_bridge("\u{feff}\n<!DOCTYPE html>\n<html>").starts_with("\n<!DOCTYPE html><script>"));
        assert!(with_bridge("<!doctype").starts_with("<script>"));
        assert!(!BRIDGE.contains("</script"));
    }

    #[test]
    fn what_is_not_there_is_refused() {
        let response = reply(None);
        assert_eq!(response.status(), StatusCode::FORBIDDEN);
        assert_eq!(response.headers()[header::CONTENT_SECURITY_POLICY], "default-src 'none'");
        assert!(response.body().is_empty());
    }
}
