//! The owner proof between the app and the brain it started
//! (`src/freefall/server/__init__.py`, `app/Sources/FreefallCore/BrainLaunch.swift`).
//!
//! The app starts its brain with a random owner token in the brain's
//! environment (`FREEFALL_OWNER_TOKEN`). The token never crosses the socket:
//! in `session.create` the app sends a fresh nonce and
//! `HMAC-SHA256(token, "freefall owner app\n" + nonce)`, and the brain answers
//! `HMAC-SHA256(token, "freefall owner brain\n" + nonce)` in
//! `session.created`. Each side proves it holds the token, and the two labels
//! keep one side's proof from being replayed as the other's. A program that
//! took the brain's port gets no frame, no state and no input; another local
//! program gets no session from the app's brain.
//!
//! SHA-256 and HMAC are written out here (FIPS 180-4, RFC 2104) so the
//! clients need no new crate: the Windows build box builds from a vendored,
//! offline crate set. Checked against the RFC 4231 vectors and Python's
//! `hmac` below.

use std::net::{SocketAddr, TcpStream};
use std::time::{Duration, Instant};

use tungstenite::Message;
use tungstenite::protocol::frame::coding::CloseCode;

/// The environment variable the brain reads its owner token from.
pub const OWNER_TOKEN_ENV: &str = "FREEFALL_OWNER_TOKEN";
/// Alias matching upstream naming.
pub const TOKEN_ENV: &str = OWNER_TOKEN_ENV;
/// The brain URL the launcher started that brain on: the token only proves
/// a brain at this address.
pub const BRAIN_ENV: &str = "FREEFALL_OWNER_BRAIN";

/// Who signs a proof.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OwnerRole {
    App,
    Brain,
}

impl OwnerRole {
    fn label(self) -> &'static [u8] {
        match self {
            OwnerRole::App => b"freefall owner app\n",
            OwnerRole::Brain => b"freefall owner brain\n",
        }
    }
}

/// A fresh random token or nonce: 32 random bytes as 64 lowercase hex
/// characters (the brain wants 32 to 128 ASCII letters and digits).
pub fn random_hex() -> Result<String, String> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).map_err(|e| format!("no random numbers from the OS: {e}"))?;
    Ok(hex(&bytes))
}

/// hex HMAC-SHA256(token, role label + nonce).
pub fn proof(token: &str, role: OwnerRole, nonce: &str) -> String {
    let mut msg = role.label().to_vec();
    msg.extend_from_slice(nonce.as_bytes());
    hex(&hmac_sha256(token.as_bytes(), &msg))
}

/// Constant-time comparison of two proofs.
pub fn proofs_match(a: &str, b: &str) -> bool {
    let (x, y) = (a.as_bytes(), b.as_bytes());
    x.len() == y.len() && x.iter().zip(y).fold(0u8, |acc, (p, q)| acc | (p ^ q)) == 0
}

/// The token the launcher gave this client for `brain`, from the
/// environment. None when it started no brain, or started it elsewhere.
pub fn from_env(brain: &str) -> Option<String> {
    let token = std::env::var(TOKEN_ENV).ok().filter(|t| t.len() >= 32)?;
    let url = std::env::var(BRAIN_ENV).ok()?;
    (url == brain).then_some(token)
}

/// What listens at a brain address.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Listener {
    Nothing,
    /// A Freefall brain: it upgrades `/v1/freefall-probe` and closes it with
    /// 1008 before any session exists (`server/__init__.py` `websocket`).
    /// No session, key or frame is involved.
    Freefall,
    /// A Freefall brain started with an owner token by another launcher or user:
    /// it refuses unauthenticated clients, so this launch must pick a free port.
    OwnerOnly,
    /// Any other program (another app holding the port).
    Other,
}

/// Probe `addr`: the connect within `timeout`, then the handshake and the
/// close within `timeout` more, however much the program there sends.
pub fn listener(addr: SocketAddr, timeout: Duration) -> Listener {
    let Ok(stream) = TcpStream::connect_timeout(&addr, timeout) else {
        return Listener::Nothing;
    };
    let deadline = Instant::now() + timeout;
    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(timeout));
    let url = format!("ws://{addr}/v1/freefall-probe");
    let Ok((mut ws, _)) = tungstenite::client::client(url.as_str(), stream) else {
        return Listener::Other;
    };
    loop {
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() || ws.get_ref().set_read_timeout(Some(left)).is_err() {
            return Listener::Other;
        }
        match ws.read() {
            Ok(Message::Close(Some(frame))) if frame.code == CloseCode::Policy => {
                return if frame.reason == "owner-only" {
                    Listener::OwnerOnly
                } else {
                    Listener::Freefall
                };
            }
            Ok(Message::Close(_)) | Err(_) => return Listener::Other,
            Ok(_) => {}
        }
    }
}

/// Where this launch's brain goes, for the address the client was given.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Place {
    /// Start our brain here. `moved`: the asked port was held by another
    /// program or another Freefall session, and this note says so.
    Start { addr: SocketAddr, moved: Option<String> },
    /// A Freefall brain someone else runs answers at the asked address: use
    /// it, unverified.
    Use(SocketAddr),
}

/// The ports tried after the asked one, as the Mac app (8766 to 8775 for 8765).
pub const MORE_PORTS: u16 = 10;

/// Pick the place for `asked` with `probe` (`listener` outside tests).
pub fn place(asked: SocketAddr, probe: &dyn Fn(SocketAddr) -> Listener) -> Result<Place, String> {
    let held_by = match probe(asked) {
        Listener::Nothing => {
            return Ok(Place::Start {
                addr: asked,
                moved: None,
            });
        }
        Listener::Freefall => return Ok(Place::Use(asked)),
        Listener::OwnerOnly => "another Freefall session",
        Listener::Other => "another program (not a Freefall brain)",
    };
    let last = asked.port().saturating_add(MORE_PORTS);
    for port in asked.port().saturating_add(1)..=last {
        let addr = SocketAddr::new(asked.ip(), port);
        if probe(addr) == Listener::Nothing {
            let moved = format!(
                "Port {} is used by {held_by}, so Freefall's brain listens on {port} this time.",
                asked.port()
            );
            return Ok(Place::Start {
                addr,
                moved: Some(moved),
            });
        }
    }
    let p = asked.port();
    let which = if cfg!(windows) {
        format!("netstat -ano | findstr :{p}")
    } else {
        format!("ss -ltnp | grep :{p}")
    };
    Err(format!(
        "Port {p} is used by {held_by}, and so are ports {} to {last}. \
         Close the program using port {p} (see which one with: {which}), then start Freefall again.",
        p.saturating_add(1)
    ))
}

/// The brain URL for `addr`.
pub fn url(addr: SocketAddr) -> String {
    format!("ws://{addr}{}", crate::protocol::SESSION_PATH)
}

fn hex(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    let mut s = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        s.push(DIGITS[(b >> 4) as usize] as char);
        s.push(DIGITS[(b & 15) as usize] as char);
    }
    s
}

pub fn hmac_sha256(key: &[u8], msg: &[u8]) -> [u8; 32] {
    let mut k = [0u8; 64];
    if key.len() > 64 {
        k[..32].copy_from_slice(&sha256(key));
    } else {
        k[..key.len()].copy_from_slice(key);
    }
    let mut inner = Vec::with_capacity(64 + msg.len());
    inner.extend(k.iter().map(|b| b ^ 0x36));
    inner.extend_from_slice(msg);
    let mut outer = Vec::with_capacity(64 + 32);
    outer.extend(k.iter().map(|b| b ^ 0x5c));
    outer.extend_from_slice(&sha256(&inner));
    sha256(&outer)
}

pub fn sha256(data: &[u8]) -> [u8; 32] {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98,
        0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
        0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8,
        0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
        0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819,
        0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
        0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    ];
    let mut msg = data.to_vec();
    let bits = (data.len() as u64).wrapping_mul(8);
    msg.push(0x80);
    while msg.len() % 64 != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bits.to_be_bytes());
    for block in msg.chunks_exact(64) {
        let mut w = [0u32; 64];
        for (i, word) in block.chunks_exact(4).enumerate() {
            w[i] = u32::from_be_bytes([word[0], word[1], word[2], word[3]]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16].wrapping_add(s0).wrapping_add(w[i - 7]).wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ (!e & g);
            let t1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        for (x, y) in h.iter_mut().zip([a, b, c, d, e, f, g, hh]) {
            *x = x.wrapping_add(y);
        }
    }
    let mut out = [0u8; 32];
    for (i, v) in h.iter().enumerate() {
        out[i * 4..i * 4 + 4].copy_from_slice(&v.to_be_bytes());
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sha256_known_answers() {
        assert_eq!(
            hex(&sha256(b"")),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(
            hex(&sha256(b"abc")),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert_eq!(
            hex(&sha256(b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq")),
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
        );
    }

    #[test]
    fn hmac_rfc4231_vectors() {
        // Test case 1.
        assert_eq!(
            hex(&hmac_sha256(&[0x0b; 20], b"Hi There")),
            "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"
        );
        // Test case 2.
        assert_eq!(
            hex(&hmac_sha256(b"Jefe", b"what do ya want for nothing?")),
            "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
        );
        // Test case 6: a key longer than the block.
        assert_eq!(
            hex(&hmac_sha256(
                &[0xaa; 131],
                b"Test Using Larger Than Block-Size Key - Hash Key First"
            )),
            "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54"
        );
    }

    #[test]
    fn proofs_match_the_brain() {
        // python3 -c 'import hmac,hashlib; print(hmac.new(b"t"*32, b"freefall owner app\n" + b"n"*32, hashlib.sha256).hexdigest())'
        let token = "t".repeat(32);
        let nonce = "n".repeat(32);
        assert_eq!(
            proof(&token, OwnerRole::App, &nonce),
            "414478ee5e3b3849c5c20943ae231d5df63f434a806eda17eb925f534425b349"
        );
        assert_ne!(
            proof(&token, OwnerRole::App, &nonce),
            proof(&token, OwnerRole::Brain, &nonce)
        );
    }

    #[test]
    fn random_hex_is_a_valid_nonce() {
        let a = random_hex().unwrap();
        let b = random_hex().unwrap();
        assert_eq!(a.len(), 64);
        assert!(a.bytes().all(|c| c.is_ascii_hexdigit()));
        assert_ne!(a, b);
        assert!(proofs_match(&a, &a.clone()) && !proofs_match(&a, &b) && !proofs_match(&a, "x"));
    }

    fn addr(port: u16) -> SocketAddr {
        SocketAddr::from(([127, 0, 0, 1], port))
    }

    #[test]
    fn another_program_on_the_port_moves_our_brain_to_the_next_free_one() {
        let free = |a: SocketAddr| {
            if a.port() == 8765 {
                Listener::Nothing
            } else {
                Listener::Other
            }
        };
        assert_eq!(
            place(addr(8765), &free),
            Ok(Place::Start {
                addr: addr(8765),
                moved: None
            })
        );
        let freefall = |_: SocketAddr| Listener::Freefall;
        assert_eq!(place(addr(8765), &freefall), Ok(Place::Use(addr(8765))));
        // 8765 is another program, 8766 a Freefall brain we cannot prove: skip both.
        let busy = |a: SocketAddr| match a.port() {
            8765 => Listener::Other,
            8766 => Listener::Freefall,
            _ => Listener::Nothing,
        };
        match place(addr(8765), &busy).unwrap() {
            Place::Start {
                addr: a,
                moved: Some(note),
            } => {
                assert_eq!(a, addr(8767));
                assert!(
                    note.contains("Port 8765 is used by another program") && note.contains("8767"),
                    "{note}"
                );
            }
            other => panic!("{other:?}"),
        }
        let full = |_: SocketAddr| Listener::Other;
        let err = place(addr(8765), &full).unwrap_err();
        assert!(err.contains("8766 to 8775"), "{err}");
        assert_eq!(url(addr(8767)), "ws://127.0.0.1:8767/v1/session");
    }

    #[test]
    fn the_probe_tells_a_freefall_brain_from_another_program_and_an_empty_port() {
        use std::io::{Read, Write};
        use std::net::TcpListener;

        let wait = Duration::from_secs(2);
        let empty = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap();
        assert_eq!(listener(empty, wait), Listener::Nothing);

        // A program that answers HTTP but is no WebSocket brain.
        let other = TcpListener::bind("127.0.0.1:0").unwrap();
        let other_addr = other.local_addr().unwrap();
        let t = std::thread::spawn(move || {
            let (mut s, _) = other.accept().unwrap();
            let mut buf = [0u8; 1024];
            let _ = s.read(&mut buf);
            let _ = s.write_all(b"HTTP/1.1 404 Not Found\r\ncontent-length: 0\r\n\r\n");
        });
        assert_eq!(listener(other_addr, wait), Listener::Other);
        t.join().unwrap();

        // A brain: upgrades the probe, then closes it with 1008.
        let brain = TcpListener::bind("127.0.0.1:0").unwrap();
        let brain_addr = brain.local_addr().unwrap();
        let t = std::thread::spawn(move || {
            let (s, _) = brain.accept().unwrap();
            let mut ws = tungstenite::accept(s).unwrap();
            let frame = tungstenite::protocol::CloseFrame {
                code: CloseCode::Policy,
                reason: "expected /v1/session".into(),
            };
            let _ = ws.close(Some(frame));
            let _ = ws.read();
        });
        assert_eq!(listener(brain_addr, wait), Listener::Freefall);
        t.join().unwrap();

        // An owner-only brain: closes the probe with 1008 and reason "owner-only".
        let owned = TcpListener::bind("127.0.0.1:0").unwrap();
        let owned_addr = owned.local_addr().unwrap();
        let t = std::thread::spawn(move || {
            let (s, _) = owned.accept().unwrap();
            let mut ws = tungstenite::accept(s).unwrap();
            let frame = tungstenite::protocol::CloseFrame {
                code: CloseCode::Policy,
                reason: "owner-only".into(),
            };
            let _ = ws.close(Some(frame));
            let _ = ws.read();
        });
        assert_eq!(listener(owned_addr, wait), Listener::OwnerOnly);
        t.join().unwrap();
    }

    #[test]
    fn owner_only_brain_on_the_port_moves_our_brain_to_the_next_free_one() {
        let owned = |a: SocketAddr| match a.port() {
            8765 => Listener::OwnerOnly,
            _ => Listener::Nothing,
        };
        match place(addr(8765), &owned).unwrap() {
            Place::Start {
                addr: a,
                moved: Some(note),
            } => {
                assert_eq!(a, addr(8766));
                assert!(
                    note.contains("Port 8765 is used by another Freefall session") && note.contains("8766"),
                    "{note}"
                );
            }
            other => panic!("{other:?}"),
        }
    }
}
