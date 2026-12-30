//! The only way out of a preview. The browser of a project makes every connection through this
//! gate (a SOCKS5 server on this computer), pages, pictures, workers and sockets alike, and the gate lets
//! through what the rules allow. `WebResourceRequested` would not see web sockets.

use super::rules::{is_loopback, Rules};
use futures_util::future::select_ok;
use std::io;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr};
use std::time::Duration;
use tauri::async_runtime::JoinHandle;
use tokio::io::{copy_bidirectional, AsyncReadExt, AsyncWriteExt};
use tokio::net::{lookup_host, TcpListener, TcpStream};
use tokio::sync::watch;
use tokio::time::{sleep, timeout};

const DONE: u8 = 0;
const NOT_ALLOWED: u8 = 2;
const NOT_REACHED: u8 = 4;

pub struct Gate {
    pub port: u16,
    rules: watch::Sender<Rules>,
    door: JoinHandle<()>,
}

impl Gate {
    pub async fn open() -> io::Result<Gate> {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).await?;
        let port = listener.local_addr()?.port();
        let (rules, watched) = watch::channel(Rules::default());
        let door = tauri::async_runtime::spawn(async move {
            loop {
                match listener.accept().await {
                    Ok((visitor, _)) => {
                        tauri::async_runtime::spawn(serve(visitor, watched.clone()));
                    }
                    Err(_) => sleep(Duration::from_millis(100)).await,
                }
            }
        });
        Ok(Gate { port, rules, door })
    }

    /// Connections that are not allowed any more end at once.
    pub fn set(&self, rules: Rules) {
        self.rules.send_if_modified(|now| {
            let is_new = *now != rules;
            *now = rules;
            is_new
        });
    }
}

impl Drop for Gate {
    fn drop(&mut self) {
        self.door.abort();
    }
}

async fn serve(mut visitor: TcpStream, mut rules: watch::Receiver<Rules>) {
    let Ok(Ok((host, port))) = timeout(Duration::from_secs(10), wish(&mut visitor)).await else { return };
    if !rules.borrow_and_update().allows_connection(&host, port) {
        let _ = answer(&mut visitor, NOT_ALLOWED).await;
        return;
    }
    let Ok(Ok(mut site)) = timeout(Duration::from_secs(20), connect(&host, port)).await else {
        let _ = answer(&mut visitor, NOT_REACHED).await;
        return;
    };
    if answer(&mut visitor, DONE).await.is_err() {
        return;
    }
    let _ = visitor.set_nodelay(true);
    let _ = site.set_nodelay(true);
    let is_over = async {
        while rules.changed().await.is_ok() {
            if !rules.borrow_and_update().allows_connection(&host, port) {
                return;
            }
        }
    };
    tokio::select! {
        _ = copy_bidirectional(&mut visitor, &mut site) => {}
        () = is_over => {}
    }
}

/// Reads where a visitor wants to go.
async fn wish(visitor: &mut TcpStream) -> io::Result<(String, u16)> {
    let refused = || io::Error::from(io::ErrorKind::InvalidData);
    let mut head = [0u8; 2];
    visitor.read_exact(&mut head).await?;
    let mut ways = vec![0u8; usize::from(head[1])];
    visitor.read_exact(&mut ways).await?;
    if head[0] != 5 || !ways.contains(&0) {
        return Err(refused());
    }
    visitor.write_all(&[5, 0]).await?;

    let mut request = [0u8; 4];
    visitor.read_exact(&mut request).await?;
    if request[..2] != [5, 1] {
        return Err(refused());
    }
    let host = match request[3] {
        1 => {
            let mut four = [0u8; 4];
            visitor.read_exact(&mut four).await?;
            Ipv4Addr::from(four).to_string()
        }
        3 => {
            let mut name = vec![0u8; usize::from(visitor.read_u8().await?)];
            visitor.read_exact(&mut name).await?;
            String::from_utf8(name).map_err(|_| refused())?.to_lowercase()
        }
        4 => {
            let mut six = [0u8; 16];
            visitor.read_exact(&mut six).await?;
            Ipv6Addr::from(six).to_string()
        }
        _ => return Err(refused()),
    };
    Ok((host, visitor.read_u16().await?))
}

async fn answer(visitor: &mut TcpStream, what: u8) -> io::Result<()> {
    visitor.write_all(&[5, what, 0, 1, 0, 0, 0, 0, 0, 0]).await
}

async fn connect(host: &str, port: u16) -> io::Result<TcpStream> {
    let addresses: Vec<SocketAddr> = if host == "localhost" {
        // A server may listen on one of the two only, and Windows takes two seconds to refuse the other.
        vec![(Ipv4Addr::LOCALHOST, port).into(), (Ipv6Addr::LOCALHOST, port).into()]
    } else if let Ok(address) = host.parse::<IpAddr>() {
        vec![(address, port).into()]
    } else {
        // A name on the web may not lead back to this computer.
        lookup_host((host, port)).await?.filter(|at| !is_loopback(&at.ip().to_string()) && !at.ip().is_unspecified()).collect()
    };
    if addresses.is_empty() {
        return Err(io::ErrorKind::NotFound.into());
    }
    select_ok(addresses.into_iter().map(|at| Box::pin(TcpStream::connect(at)))).await.map(|(site, _)| site)
}

#[cfg(test)]
mod tests {
    use super::super::rules::Asked;
    use super::*;

    async fn site() -> u16 {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).await.unwrap();
        let port = listener.local_addr().unwrap().port();
        tokio::spawn(async move {
            while let Ok((mut one, _)) = listener.accept().await {
                tokio::spawn(async move {
                    let mut byte = [0u8; 1];
                    while one.read_exact(&mut byte).await.is_ok() && one.write_all(&byte).await.is_ok() {}
                });
            }
        });
        port
    }

    async fn visit(gate: &Gate, host: &str, port: u16) -> (TcpStream, u8) {
        let mut visitor = TcpStream::connect((Ipv4Addr::LOCALHOST, gate.port)).await.unwrap();
        visitor.write_all(&[5, 1, 0]).await.unwrap();
        let mut hello = [0u8; 2];
        visitor.read_exact(&mut hello).await.unwrap();
        let mut request = vec![5, 1, 0, 3, host.len() as u8];
        request.extend(host.as_bytes());
        request.extend(port.to_be_bytes());
        visitor.write_all(&request).await.unwrap();
        let mut answer = [0u8; 10];
        visitor.read_exact(&mut answer).await.unwrap();
        (visitor, answer[1])
    }

    #[test]
    fn lets_through_what_the_rules_allow() {
        tauri::async_runtime::block_on(async {
            let gate = Gate::open().await.unwrap();
            let (open, closed) = (site().await, site().await);
            assert_eq!(visit(&gate, "localhost", open).await.1, NOT_ALLOWED);

            let allow = |ports: Vec<u16>| gate.set(Rules::new(&Asked { ports, ..Default::default() }, None));
            allow(vec![open]);
            let (mut visitor, answer) = visit(&gate, "localhost", open).await;
            assert_eq!(answer, DONE);
            visitor.write_all(b"x").await.unwrap();
            assert_eq!(visitor.read_u8().await.unwrap(), b'x');
            assert_eq!(visit(&gate, "127.0.0.1", closed).await.1, NOT_ALLOWED);

            // A port that stops belonging to the project ends its connections too.
            allow(vec![]);
            let end = timeout(Duration::from_secs(5), visitor.read_u8()).await.unwrap();
            assert!(end.is_err());
        });
    }
}
