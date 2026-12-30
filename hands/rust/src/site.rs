//! Which site a web address belongs to.

/// Longer texts and addresses are cut.
pub const MAX_TEXT: usize = 2_000;

struct Parts<'a> {
    scheme: &'a str,
    /// Where the name and password stand, with the sign behind them.
    login: Option<std::ops::Range<usize>>,
    host: &'a str,
    port: Option<u32>,
}

/// The site of an address, or `around` when the address has none of its own (`about:` and `data:`).
pub fn of(address: Option<&str>, around: Option<&str>) -> Option<String> {
    let mut raw = address?.trim();
    let mut inherited = around;
    while let Some(inner) = after_blob(raw) {
        // A blob belongs only to the address inside it, never to the page around it.
        inherited = None;
        raw = inner;
    }
    if starts(raw, "about:") || starts(raw, "data:") {
        return inherited.filter(|site| !site.is_empty()).map(str::to_owned);
    }
    if starts(raw, "file:") {
        return Some("file:".into());
    }
    let parts = parse(raw)?;
    let scheme = parts.scheme.to_lowercase();
    let mut host = parts.host.to_lowercase();
    if host.ends_with('.') {
        host.pop();
    }
    if scheme != "http" && scheme != "https" {
        return Some(if host.is_empty() { format!("{scheme}:") } else { format!("{scheme}://{host}") });
    }
    if host.is_empty() {
        return None;
    }
    if let Some(rest) = host.strip_prefix("www.") {
        if rest.contains('.') && !rest.starts_with('.') {
            host = rest.to_owned();
        }
    }
    let usual = if scheme == "https" { 443 } else { 80 };
    Some(match parts.port {
        Some(port) if port != usual => format!("{host}:{port}"),
        _ => host,
    })
}

/// Resolves nested frames from outermost to innermost.
pub fn nested<'a>(addresses: impl IntoIterator<Item = Option<&'a str>>) -> Option<String> {
    addresses.into_iter().fold(None, |site, address| of(address, site.as_deref()))
}

/// Removes credentials and `data:` bodies so passwords and huge payloads never leave the hands.
pub fn clean(raw: &str) -> Option<String> {
    let mut prefix = String::new();
    let mut current = raw.trim();
    while let Some(inner) = after_blob(current) {
        prefix.push_str("blob:");
        current = inner;
    }
    let cleaned = if starts(current, "data:") {
        prefix + current.split(',').next().unwrap_or(current)
    } else if let Some(login) = parse(current).and_then(|parts| parts.login) {
        prefix + &current[..login.start] + &current[login.end..]
    } else {
        prefix + current
    };
    (!cleaned.is_empty()).then(|| cleaned.chars().take(MAX_TEXT).collect())
}

/// An `http` or `https` address with a host, as it was given.
pub fn web(raw: &str) -> Option<&str> {
    let address = raw.trim();
    let parts = parse(address)?;
    let is_web = parts.scheme.eq_ignore_ascii_case("http") || parts.scheme.eq_ignore_ascii_case("https");
    (is_web && !parts.host.is_empty() && !address.contains(char::is_whitespace)).then_some(address)
}

fn starts(text: &str, with: &str) -> bool {
    text.get(..with.len()).is_some_and(|start| start.eq_ignore_ascii_case(with))
}

fn after_blob(text: &str) -> Option<&str> {
    starts(text, "blob:").then(|| text[5..].trim())
}

fn parse(text: &str) -> Option<Parts<'_>> {
    let colon = text.find(':')?;
    let scheme = &text[..colon];
    // One letter is a drive, as in `C:\`.
    let is_scheme = scheme.len() > 1
        && scheme.starts_with(|letter: char| letter.is_ascii_alphabetic())
        && scheme.chars().all(|letter| letter.is_ascii_alphanumeric() || "+.-".contains(letter));
    if !is_scheme {
        return None;
    }
    let nothing = Parts { scheme, login: None, host: "", port: None };
    let Some(rest) = text[colon + 1..].strip_prefix("//") else { return Some(nothing) };
    let begin = colon + 3;
    let authority = &rest[..rest.find(['/', '?', '#', '\\']).unwrap_or(rest.len())];
    let login = authority.rfind('@').map(|at| begin..begin + at + 1);
    let place = &authority[login.as_ref().map_or(0, |login| login.len())..];
    let split = if place.starts_with('[') { place.find(']').map(|end| end + 1)? } else { place.find(':').unwrap_or(place.len()) };
    let (host, port) = place.split_at(split);
    let port = match port.strip_prefix(':') {
        Some("") => None,
        Some(digits) => Some(digits.parse().ok()?),
        None if port.is_empty() => None,
        None => return None,
    };
    Some(Parts { scheme, login, host, port })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn http_and_https_give_the_host() {
        for (address, expected) in [
            ("https://example.com/a/b?c=1#d", "example.com"),
            ("http://example.com", "example.com"),
            ("HTTPS://WWW.Example.COM/Path", "example.com"),
            ("https://www.sub.example.com/", "sub.example.com"),
            ("https://www2.example.com/", "www2.example.com"),
            ("https://sub.www.example.com/", "sub.www.example.com"),
            ("https://www.com/", "www.com"),
            ("https://www.example.com./path", "example.com"),
            ("https://alice:secret@www.example.com/a", "example.com"),
            ("https://example.com/hello world?q=a b", "example.com"),
            ("http://www.example.com:80/a", "example.com"),
            ("https://www.example.com:443/a", "example.com"),
            ("https://www.example.com:8443/a", "example.com:8443"),
            ("http://127.0.0.1:8080/", "127.0.0.1:8080"),
            ("http://[::1]:8080/a", "[::1]:8080"),
            ("http://[::1]:80/a", "[::1]"),
            ("https://[2001:DB8::1]/a", "[2001:db8::1]"),
        ] {
            assert_eq!(of(Some(address), None).as_deref(), Some(expected), "{address}");
        }
    }

    #[test]
    fn a_blob_gives_the_address_inside_it() {
        for (address, expected) in [
            ("blob:https://www.Example.com/550e8400-e29b-41d4-a716-446655440000", "example.com"),
            ("blob:https://example.com:8443/550e8400", "example.com:8443"),
            ("blob:http://example.com:80/550e8400", "example.com"),
            ("BLOB:chrome-extension://abcdef/550e8400", "chrome-extension://abcdef"),
            ("blob:file:///Users/jane/report.html", "file:"),
        ] {
            assert_eq!(of(Some(address), Some("other.example")).as_deref(), Some(expected), "{address}");
        }
        for address in ["blob:null/550e8400", "blob:", "blob:about:blank", "blob:data:text/html,<h1>Hi</h1>"] {
            assert_eq!(of(Some(address), Some("bank.example")), None, "{address}");
        }
    }

    #[test]
    fn about_and_data_take_the_site_around_them() {
        for address in ["about:blank", "about:srcdoc", "ABOUT:BLANK", "data:text/html,<h1>Hello world</h1>", "DATA:text/plain;base64,SGk="] {
            assert_eq!(of(Some(address), Some("example.com")).as_deref(), Some("example.com"));
            assert_eq!(of(Some(address), None), None);
            assert_eq!(of(Some(address), Some("")), None);
        }
    }

    #[test]
    fn other_schemes_keep_scheme_and_host() {
        for (address, expected) in [
            ("file:///Users/jane/invoice.html", "file:"),
            ("file://localhost/Users/jane/My Report.html", "file:"),
            ("FILE:///C:/a.html", "file:"),
            ("chrome://settings/privacy", "chrome://settings"),
            ("chrome-extension://abcdef123456/popup.html", "chrome-extension://abcdef123456"),
            ("ftp://Files.Example.com/pub/a.zip", "ftp://files.example.com"),
            ("mailto:alice@example.com", "mailto:"),
            ("favorites://", "favorites:"),
        ] {
            assert_eq!(of(Some(address), Some("example.com")).as_deref(), Some(expected), "{address}");
        }
        for address in ["", "   ", "not a url", "/Users/jane/a.html", r"C:\Users\jane\a.html", "https://", "http:///path"] {
            assert_eq!(of(Some(address), None), None, "{address}");
        }
    }

    #[test]
    fn nested_frames_resolve_from_the_outermost_to_the_innermost() {
        assert_eq!(nested([Some("https://shop.example/orders"), Some("https://pay.example/frame"), Some("about:srcdoc")]).as_deref(), Some("pay.example"));
        assert_eq!(nested([Some("https://shop.example/orders"), Some("data:text/html")]).as_deref(), Some("shop.example"));
        assert_eq!(nested([Some("https://shop.example/orders"), None, Some("about:blank")]), None);
        assert_eq!(nested([Some("https://shop.example/orders"), Some("blob:about:blank")]), None);
    }

    #[test]
    fn an_address_has_no_credentials_and_no_data() {
        for (raw, expected) in [
            ("https://alice:secret@www.example.com:8443/a?x=1#f", "https://www.example.com:8443/a?x=1#f"),
            ("  https://alice@example.com/b  ", "https://example.com/b"),
            ("https://:secret@example.com/c", "https://example.com/c"),
            ("blob:https://alice:secret@example.com/uuid", "blob:https://example.com/uuid"),
            ("mailto:alice@example.com", "mailto:alice@example.com"),
            ("data:text/html;base64,PGgxPlNlY3JldDwvaDE+", "data:text/html;base64"),
            ("data:,secret", "data:"),
        ] {
            assert_eq!(clean(raw).as_deref(), Some(expected));
        }
        let long = clean(&format!("https://alice:secret@example.com/{}", "a".repeat(3_000))).unwrap();
        assert_eq!(long.len(), MAX_TEXT);
        assert!(!long.contains("secret"));
        assert_eq!(clean(""), None);
    }

    #[test]
    fn only_http_and_https_addresses_may_be_opened() {
        assert_eq!(web("https://example.com/search?q=1"), Some("https://example.com/search?q=1"));
        assert_eq!(web("  http://localhost:8080/app "), Some("http://localhost:8080/app"));
        for bad in ["", "javascript:alert(1)", "file:///etc/passwd", "ssh://host", "https://", "not a url", "https://example.com/ --flag"] {
            assert_eq!(web(bad), None, "{bad}");
        }
    }
}
