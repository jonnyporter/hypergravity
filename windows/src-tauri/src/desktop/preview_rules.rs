//! Which addresses Preview may open, as `PreviewNavigationPolicy` decides it on the Mac: the ports
//! that run for the project, and web origins that a person allowed. Everything else is refused,
//! above all the port of the helper and of the model server.

use serde::Deserialize;
use std::collections::BTreeSet;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};
use tauri::Url;

/// The usual ports of the helper and of LM Studio. They stay closed when others are in use.
const ALWAYS_BLOCKED: [u16; 2] = [8765, 1234];
const MOST: usize = 200;

/// What the page of the app says about the project of its session.
#[derive(Clone, Debug, Default, Deserialize)]
pub struct Asked {
    pub ports: Vec<u16>,
    pub origins: Vec<String>,
    /// More ports that nothing may reach, such as the one of the model server.
    #[serde(default)]
    pub blocked: Vec<u16>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Rules {
    ports: BTreeSet<u16>,
    /// Host and port of each allowed origin. Only https has a place here.
    origins: BTreeSet<(String, u16)>,
}

impl Rules {
    pub fn new(asked: &Asked, helper: Option<u16>) -> Self {
        let blocked: BTreeSet<u16> = ALWAYS_BLOCKED.into_iter().chain(helper).chain(asked.blocked.iter().copied()).collect();
        let is_open = |port: &u16| *port != 0 && !blocked.contains(port);
        Rules {
            ports: asked.ports.iter().copied().take(MOST).filter(is_open).collect(),
            origins: asked
                .origins
                .iter()
                .take(MOST)
                .filter_map(|origin| normal_origin(origin))
                .filter_map(|origin| split(&origin))
                .filter(|(scheme, host, port)| *scheme == "https" && is_external(host) && is_open(port))
                .map(|(_, host, port)| (host, port))
                .collect(),
        }
    }

    /// Whether a page or a frame may go to this address.
    pub fn allows(&self, raw: &str) -> bool {
        let raw = raw.trim();
        if raw.eq_ignore_ascii_case("about:blank") {
            return true;
        }
        let Some((scheme, host, port)) = split(raw) else { return false };
        match scheme {
            "http" => is_loopback(&host) && self.ports.contains(&port),
            _ => self.origins.contains(&(host, port)),
        }
    }

    /// Whether anything in a page may connect there: pictures, scripts and sockets too.
    pub fn allows_connection(&self, host: &str, port: u16) -> bool {
        let host = bare(host);
        if is_loopback(&host) {
            return self.ports.contains(&port);
        }
        self.origins.contains(&(host, port))
    }

    /// What two windows on the same project may reach together.
    pub fn joined<'a>(all: impl Iterator<Item = &'a Rules>) -> Rules {
        let mut joined = Rules::default();
        for one in all {
            joined.ports.extend(&one.ports);
            joined.origins.extend(one.origins.iter().cloned());
        }
        joined
    }
}

fn bare(host: &str) -> String {
    let host = host.trim().to_lowercase();
    let inner = host.strip_prefix('[').and_then(|host| host.strip_suffix(']')).map(str::to_string);
    inner.unwrap_or(host)
}

/// Scheme, host without brackets, and port of a web address without a name or a password in it.
fn split(raw: &str) -> Option<(&'static str, String, u16)> {
    if raw.is_empty() || raw.len() > 8192 || raw.contains('\\') || raw.chars().any(char::is_control) {
        return None;
    }
    let after = raw.split_once("://")?.1;
    let authority = after.split(['/', '?', '#']).next()?;
    if authority.contains(['%', '@']) {
        return None;
    }
    let url = Url::parse(raw).ok()?;
    let scheme = match url.scheme() {
        "http" => "http",
        "https" => "https",
        _ => return None,
    };
    let host = bare(url.host_str()?);
    let port = url.port_or_known_default().filter(|port| *port != 0)?;
    (!host.is_empty()).then_some((scheme, host, port))
}

/// `https://app.example.com` for an address that is an origin and nothing more. Only this computer may do without https.
pub fn normal_origin(raw: &str) -> Option<String> {
    let raw = raw.trim();
    if raw.contains(['*', '?', '#']) || raw.chars().any(char::is_whitespace) {
        return None;
    }
    let after = raw.split_once("://")?.1;
    if after.split_once('/').is_some_and(|(_, path)| !path.is_empty()) {
        return None;
    }
    let (scheme, host, port) = split(raw)?;
    if scheme == "http" && !is_loopback(&host) {
        return None;
    }
    let host = if host.contains(':') { format!("[{host}]") } else { host };
    let usual = if scheme == "https" { 443 } else { 80 };
    Some(if port == usual { format!("{scheme}://{host}") } else { format!("{scheme}://{host}:{port}") })
}

fn address_of(host: &str) -> Option<IpAddr> {
    let address = host.parse::<IpAddr>().ok()?;
    Some(match address {
        IpAddr::V6(six) => six.to_ipv4_mapped().map_or(address, IpAddr::V4),
        IpAddr::V4(_) => address,
    })
}

/// This computer under its own names.
pub fn is_loopback(host: &str) -> bool {
    host == "localhost" || address_of(host).is_some_and(|address| address.is_loopback())
}

/// Also the names that lead to this computer in other ways.
fn is_any_loopback(host: &str) -> bool {
    let host = host.trim_end_matches('.');
    if is_loopback(host) || host.ends_with(".localhost") {
        return true;
    }
    match address_of(host) {
        Some(IpAddr::V4(four)) => four.octets()[0] == 0,
        Some(IpAddr::V6(six)) => six == Ipv6Addr::UNSPECIFIED,
        None => false,
    }
}

fn is_external(host: &str) -> bool {
    !is_any_loopback(host)
        && host.contains('.')
        && host.parse::<Ipv4Addr>().is_err()
        && host.ends_with(|last: char| last.is_ascii_lowercase())
        && !host.ends_with(".local")
        && host.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'.')
}

/// Whether a cookie of this domain goes to this origin.
pub fn cookie_reaches(domain: &str, origin: &str) -> bool {
    let Some((_, host, _)) = normal_origin(origin).as_deref().and_then(split) else { return false };
    let domain = bare(domain);
    let domain = domain.trim_matches('.');
    !domain.is_empty() && (domain == host || host.ends_with(&format!(".{domain}")))
}

/// The same project always has the same words here, however its path is written.
pub fn store_words(project: &str) -> Option<String> {
    let path = project.trim().replace('/', "\\");
    let path = path.trim_end_matches('\\').to_lowercase();
    (!path.is_empty() && path.len() <= 32_000 && !path.chars().any(char::is_control)).then(|| format!("hypergravity.preview.store.v1:{path}"))
}

/// A name for the folder of a project, from the digest of its words.
pub fn store_name(digest: &[u8; 32]) -> String {
    let mut bytes = [0u8; 16];
    bytes.copy_from_slice(&digest[..16]);
    bytes[6] = (bytes[6] & 0x0F) | 0x50;
    bytes[8] = (bytes[8] & 0x3F) | 0x80;
    let hex: String = bytes.iter().map(|byte| format!("{byte:02x}")).collect();
    format!("{}-{}-{}-{}-{}", &hex[..8], &hex[8..12], &hex[12..16], &hex[16..20], &hex[20..])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rules() -> Rules {
        let asked = Asked {
            ports: vec![5173, 8765, 1234, 9123, 0],
            origins: vec!["https://docs.stripe.com".into(), "https://localhost:5173".into(), "https://127.0.0.1".into()],
            blocked: vec![9123],
        };
        Rules::new(&asked, Some(41_000))
    }

    #[test]
    fn opens_ports_of_the_project_and_exact_origins() {
        let rules = rules();
        for good in [
            "http://127.0.0.1:5173/checkout",
            "http://localhost:5173/",
            "http://[::1]:5173/app",
            "https://docs.stripe.com/api",
            "https://docs.stripe.com:443/api?q=a%20b@c",
            "about:blank",
        ] {
            assert!(rules.allows(good), "{good}");
        }
    }

    #[test]
    fn never_opens_the_helper_or_the_model_server() {
        let rules = Rules::new(&Asked { ports: vec![5173, 8765, 1234, 9123, 41_000], origins: vec!["https://example.org:8765".into()], blocked: vec![9123] }, Some(41_000));
        for port in [8765, 1234, 9123, 41_000] {
            for host in ["127.0.0.1", "localhost", "[::1]", "127.0.0.2", "[::ffff:127.0.0.1]", "0.0.0.0"] {
                assert!(!rules.allows(&format!("http://{host}:{port}/api/status")), "{host}:{port}");
                assert!(!rules.allows_connection(host, port), "{host}:{port}");
            }
        }
        assert!(!rules.allows("https://example.org:8765/"));
        assert!(!rules.allows_connection("example.org", 8765));
    }

    #[test]
    fn refuses_everything_else() {
        let rules = rules();
        for bad in [
            "http://127.0.0.1:3000/",
            "http://0.0.0.0:5173/",
            "http://app.localhost:5173/",
            "https://api.stripe.com/v1",
            "http://docs.stripe.com/api",
            "https://docs.stripe.com:8443/",
            "https://docs.stripe.com./",
            "https://user:pass@docs.stripe.com/",
            "https://docs%2Estripe.com/",
            "https://localhost:5173/",
            "https://127.0.0.1/",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "data:text/html,hi",
            "about:srcdoc",
            "http://localhost:5173\\@evil.com",
            "",
        ] {
            assert!(!rules.allows(bad), "{bad}");
        }
    }

    #[test]
    fn connections_follow_the_same_rules() {
        let rules = rules();
        assert!(rules.allows_connection("localhost", 5173));
        assert!(rules.allows_connection("::1", 5173));
        assert!(rules.allows_connection("docs.stripe.com", 443));
        assert!(!rules.allows_connection("docs.stripe.com", 80));
        assert!(!rules.allows_connection("fonts.example.com", 443));
        assert!(!rules.allows_connection("localhost", 443));
    }

    #[test]
    fn origins_are_exact() {
        assert_eq!(normal_origin(" HTTPS://App.Example.com:443/ ").as_deref(), Some("https://app.example.com"));
        assert_eq!(normal_origin("http://localhost:3000").as_deref(), Some("http://localhost:3000"));
        assert_eq!(normal_origin("http://[::1]:80").as_deref(), Some("http://[::1]"));
        for bad in ["http://example.com", "https://*.example.com", "https://a.com/x", "https://a.com?x", "https://u@a.com", "a.com", "ftp://a.com"] {
            assert_eq!(normal_origin(bad), None, "{bad}");
        }
    }

    #[test]
    fn cookies_reach_their_domain_and_below() {
        assert!(cookie_reaches(".stripe.com", "https://docs.stripe.com"));
        assert!(cookie_reaches("localhost", "http://localhost:4173"));
        assert!(!cookie_reaches(".stripe.com", "https://evil.com"));
        assert!(!cookie_reaches("stripe.com", "https://notstripe.com"));
        assert!(!cookie_reaches("", "https://a.com"));
    }

    #[test]
    fn a_project_keeps_its_store() {
        let words = store_words(r"C:\Work\App-a").unwrap();
        assert_eq!(store_words("c:/work/app-A/").unwrap(), words);
        assert_ne!(store_words(r"C:\Work\App-b").unwrap(), words);
        assert_eq!(store_words("  "), None);
        assert_eq!(store_name(&[0xFF; 32]), "ffffffff-ffff-5fff-bfff-ffffffffffff");
    }

    #[test]
    fn windows_on_one_project_share_what_they_reach() {
        let one = Rules::new(&Asked { ports: vec![3000], ..Default::default() }, None);
        let two = Rules::new(&Asked { ports: vec![4000], ..Default::default() }, None);
        let both = Rules::joined([&one, &two].into_iter());
        assert!(both.allows_connection("localhost", 3000) && both.allows_connection("localhost", 4000));
        assert!(!Rules::joined([].into_iter()).allows_connection("localhost", 3000));
    }
}
