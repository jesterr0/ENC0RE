//! The client's address, corrected for a trusted reverse proxy.
//!
//! Like uvicorn's proxy headers with `ENC0RE_FORWARDED_ALLOW_IPS`: when the
//! direct peer is trusted, the client is the rightmost X-Forwarded-For entry
//! that isn't itself a trusted proxy. Behind a proxy that isn't trusted, every
//! member shares the proxy's address (docs/operating/installation.md, step 5).

use std::net::{IpAddr, SocketAddr};

use axum::extract::ConnectInfo;
use axum::http::request::Parts;

pub fn client_address(parts: &Parts, trusted: &[String]) -> String {
    let Some(ConnectInfo(peer)) = parts.extensions.get::<ConnectInfo<SocketAddr>>() else {
        return "unknown".to_owned();
    };
    let peer = peer.ip();
    if !is_trusted(&peer.to_string(), trusted) {
        return peer.to_string();
    }
    let forwarded: Vec<String> = parts
        .headers
        .get_all("x-forwarded-for")
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
        .collect();
    forwarded
        .iter()
        .rev()
        .find(|host| !is_trusted(host, trusted))
        .or_else(|| forwarded.first())
        .cloned()
        .unwrap_or_else(|| peer.to_string())
}

fn is_trusted(host: &str, trusted: &[String]) -> bool {
    trusted.iter().any(|entry| entry == "*" || matches(host, entry))
}

/// A literal address or an IPv4/IPv6 network in CIDR form.
fn matches(host: &str, entry: &str) -> bool {
    if host == entry {
        return true;
    }
    let Ok(ip) = host.parse::<IpAddr>() else {
        return false;
    };
    let Some((net, bits)) = entry.split_once('/') else {
        return entry.parse::<IpAddr>().is_ok_and(|e| e == ip);
    };
    let (Ok(net), Ok(bits)) = (net.parse::<IpAddr>(), bits.parse::<u32>()) else {
        return false;
    };
    match (ip, net) {
        (IpAddr::V4(ip), IpAddr::V4(net)) if bits <= 32 => {
            let mask = if bits == 0 { 0 } else { u32::MAX << (32 - bits) };
            u32::from(ip) & mask == u32::from(net) & mask
        }
        (IpAddr::V6(ip), IpAddr::V6(net)) if bits <= 128 => {
            let mask = if bits == 0 { 0 } else { u128::MAX << (128 - bits) };
            u128::from(ip) & mask == u128::from(net) & mask
        }
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::Request;

    fn parts(peer: &str, xff: Option<&str>) -> Parts {
        let mut builder = Request::builder();
        if let Some(xff) = xff {
            builder = builder.header("x-forwarded-for", xff);
        }
        let (mut parts, ()) = builder.body(()).unwrap().into_parts();
        parts.extensions.insert(ConnectInfo(peer.parse::<SocketAddr>().unwrap()));
        parts
    }

    #[test]
    fn untrusted_peer_is_the_client() {
        let trusted = vec!["127.0.0.1".to_owned()];
        assert_eq!(client_address(&parts("10.0.0.5:1", Some("1.1.1.1")), &trusted), "10.0.0.5");
    }

    #[test]
    fn trusted_proxy_forwards_the_client() {
        let trusted = vec!["127.0.0.1".to_owned(), "172.16.0.0/12".to_owned()];
        let p = parts("127.0.0.1:1", Some("8.8.8.8, 9.9.9.9, 172.18.0.2"));
        assert_eq!(client_address(&p, &trusted), "9.9.9.9");
        assert_eq!(client_address(&parts("127.0.0.1:1", None), &trusted), "127.0.0.1");
    }

    #[test]
    fn cidr_matching() {
        assert!(matches("172.18.0.2", "172.16.0.0/12"));
        assert!(!matches("172.32.0.1", "172.16.0.0/12"));
        assert!(matches("::1", "::1/128"));
        assert!(matches("1.2.3.4", "0.0.0.0/0"));
    }
}
