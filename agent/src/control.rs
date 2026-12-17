// Only service entries from this machine's own inventory can be selected.
// The server cannot supply a destination address when it opens a connection.
use super::*;
use std::{collections::BTreeSet, net::Ipv4Addr};
use tokio::{io::{AsyncReadExt, AsyncWriteExt}, net::TcpStream};

fn service(url: &str) -> Option<String> {
    let parsed = Url::parse(url).ok()?;
    if !matches!(parsed.scheme(), "ssh" | "http" | "https")
        || !parsed.username().is_empty() || parsed.password().is_some()
        || parsed.query().is_some() || parsed.fragment().is_some()
        || !matches!(parsed.path(), "" | "/") {
        return None;
    }
    let ip = parsed.host_str()?.parse::<Ipv4Addr>().ok()?;
    let port = parsed.port_or_known_default().or_else(|| (parsed.scheme() == "ssh").then_some(22))?;
    if !ip.is_private() || port == 0 { return None; }
    Some(format!("{}://{ip}:{port}", parsed.scheme()))
}

fn is_portainer(image: &str) -> bool {
    let name = image.rsplit('/').next().unwrap_or("").split([':', '@']).next().unwrap_or("");
    matches!(name, "portainer" | "portainer-ce" | "portainer-ee")
}

// A Portainer container on the same Docker network may only expose its API
// to peers. Only consider its own declared ports, never neighboring hosts.
async fn exposed(id: &str, ports: &str, candidates: &mut BTreeSet<String>) {
    if !id.bytes().all(|c| c.is_ascii_hexdigit()) || id.is_empty() { return; }
    let Some(ips) = host::output(&["inspect", "--type", "container", "--format",
        "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}", id]).await else { return };
    for ip in ips.split_whitespace().take(4) {
        for (scheme, port) in [("https", 9443), ("http", 9000)] {
            if ports.split(", ").any(|p| p == format!("{port}/tcp")) {
                if let Some(value) = service(&format!("{scheme}://{ip}:{port}")) {
                    candidates.insert(value);
                }
            }
        }
    }
}

fn published(entries: &mut BTreeSet<String>, gateway: &str, image: &str, ports: &str) {
    let portainer = is_portainer(image);
    for mapping in ports.split(", ") {
        let Some((host, target)) = mapping.split_once("->") else {continue};
        let Some((ip, port)) = host.split_once(':') else {continue};
        let scheme = match target {
            "22/tcp" => "ssh",
            "9000/tcp" if portainer => "http",
            "9443/tcp" if portainer => "https",
            _ => continue,
        };
        let ip = if ip == "0.0.0.0" { gateway } else { ip };
        if let Some(value) = service(&format!("{scheme}://{ip}:{port}")) {
            entries.insert(value);
        }
    }
}

async fn inventory() -> (BTreeSet<String>, BTreeSet<String>) {
    let mut local = BTreeSet::new();
    let mut result = BTreeSet::new();
    for item in setting("AGENT_RELAY_TARGETS").unwrap_or_default().split(',').take(64) {
        if let Some(value) = service(item.trim()) { result.insert(value); }
    }
    if setting("AGENT_RELAY_DISCOVERY").as_deref() == Some("1") {
        let hosts = std::fs::read_to_string("/etc/hosts").unwrap_or_default();
        let gateway = hosts.lines().find_map(|line| {
            let mut fields = line.split_whitespace();
            let ip = fields.next()?;
            fields.any(|x| x == "host.docker.internal").then_some(ip)
        }).unwrap_or_default();
        // Docker Desktop resolves the host gateway in DNS without an /etc/hosts entry.
        let resolved;
        let gateway = if gateway.is_empty() && setting("AGENT_BUILTIN").as_deref() == Some("1") {
            resolved = match timeout(Duration::from_secs(2), tokio::net::lookup_host(("host.docker.internal", 0))).await {
                Ok(Ok(mut ips)) => ips.find(|addr| matches!(addr.ip(), std::net::IpAddr::V4(ip) if ip.is_private()))
                    .map(|addr| addr.ip().to_string()).unwrap_or_default(),
                _ => String::new(),
            };
            resolved.as_str()
        } else { gateway };
        if let Some(rows) = host::output(&["ps", "--format", "{{.ID}} {{.Image}} {{.Ports}}"]).await {
            let mut candidates = BTreeSet::new();
            for row in rows.lines() {
                let mut fields = row.splitn(3, ' ');
                if let (Some(id), Some(image), Some(ports)) = (fields.next(), fields.next(), fields.next()) {
                    published(&mut local, gateway, image, ports);
                    if is_portainer(image) && !ports.contains("->9000/tcp") && !ports.contains("->9443/tcp") {
                        exposed(id, ports, &mut candidates).await;
                    }
                }
            }
            let mut checks = tokio::task::JoinSet::new();
            for url in candidates.into_iter().take(16) {
                checks.spawn(async move {
                    let addr = url.split_once("://")?.1;
                    timeout(Duration::from_secs(1), TcpStream::connect(addr)).await.ok()?.ok()?;
                    Some(url)
                });
            }
            while let Some(result) = checks.join_next().await {
                if let Ok(Some(url)) = result { local.insert(url); }
            }
        }
    }
    let entries = local.iter().chain(result.iter()).cloned().collect::<BTreeSet<_>>();
    (entries.into_iter().take(64).collect(), local.into_iter().take(64).collect())
}

fn endpoint_cfg(mut cfg: Config, path: &str) -> Config {
    let prefix = cfg.endpoint.path().trim_end_matches("/agent").to_string();
    cfg.endpoint.set_path(&format!("{prefix}/{path}"));
    cfg
}

async fn connect_service(cfg: Config, entry: String, ticket: String) -> Result<()> {
    let mut req = endpoint_cfg(cfg, "agent-service").request()?;
    req.headers_mut().insert("x-app2docker-request", ticket.parse()?);
    let (mut ws, _) = timeout(Duration::from_secs(10), connect_async(req)).await??;
    let address = entry.split_once("://").context("invalid service")?.1;
    let mut service = timeout(Duration::from_secs(7), TcpStream::connect(address)).await??;
    ws.send(Message::Text("connected".into())).await?;
    let mut buf = vec![0; 64 * 1024];
    loop {
        tokio::select! {
            frame = ws.next() => match frame.context("closed")?? {
                Message::Binary(b) => service.write_all(&b).await?,
                Message::Ping(_) => ws.flush().await?,
                Message::Pong(_) => (),
                _ => break,
            },
            n = service.read(&mut buf) => {
                let n = n?;
                if n == 0 { break; }
                ws.send(Message::Binary(buf[..n].to_vec().into())).await?;
            }
            _ = tokio::time::sleep(Duration::from_secs(180)) => break,
        }
    }
    let _ = ws.close(None).await;
    Ok(())
}

async fn session(cfg: &Config, mode: &watch::Sender<bool>) -> Result<()> {
    let request = endpoint_cfg(cfg.clone(), "agent-control").request()?;
    let (mut ws, _) = timeout(Duration::from_secs(12), connect_async(request)).await??;
    let mut entries = BTreeSet::new();
    let mut beat = interval(Duration::from_secs(20));
    let mut services = tokio::task::JoinSet::new();
    loop {
        tokio::select! {
            _ = beat.tick() => {
                let (all, local) = inventory().await;
                entries = all;
                ws.send(Message::Text(json!({"version":VERSION,"services":entries,"local":local}).to_string().into())).await?;
            }
            Some(_) = services.join_next() => (),
            frame = ws.next() => match frame.context("closed")?? {
                Message::Text(text) => {
                    let msg: Value = serde_json::from_str(&text)?;
                    match msg["type"].as_str() {
                        Some("purpose") => {
                            let build = msg["purpose"] == "build" && cfg.token.starts_with("join_");
                            if build != *mode.borrow() { mode.send(build)?; }
                        }
                        Some("service") if services.len() < 16 => {
                            let entry = msg["service"].as_str().unwrap_or_default();
                            if entries.contains(entry) {
                                let ticket = msg["ticket"].as_str().context("ticket")?.to_string();
                                services.spawn(connect_service(cfg.clone(), entry.to_string(), ticket));
                            }
                        }
                        _ => (),
                    }
                }
                Message::Ping(_) => ws.flush().await?,
                Message::Pong(_) => (),
                _ => break,
            }
        }
    }
    Ok(())
}

pub async fn run(cfg: Config, mode: watch::Sender<bool>) {
    loop {
        let _ = session(&cfg, &mode).await;
        tokio::time::sleep(Duration::from_secs(5)).await;
    }
}

#[test]
fn only_private_registered_services() {
    assert_eq!(service("ssh://192.168.2.3").unwrap(), "ssh://192.168.2.3:22");
    for url in ["http://169.254.169.254", "ssh://localhost", "https://8.8.8.8:443",
                "http://user@10.1.2.3:9000", "http://10.1.2.3/a"] {
        assert!(service(url).is_none());
    }
    let mut entries = BTreeSet::new();
    published(&mut entries, "172.18.0.1", "portainer/portainer-ce:latest",
              "0.0.0.0:9444->9443/tcp, 0.0.0.0:7000->7000/tcp");
    assert_eq!(entries.len(), 1);
    assert!(entries.contains("https://172.18.0.1:9444"));
}


#[test]
fn identifies_local_portainer_by_image_and_published_tcp_port() {
    let mut entries = BTreeSet::new();
    for image in ["portainer/agent", "portainer/portainer-agent", "other/web"] {
        published(&mut entries, "172.17.0.1", image, "0.0.0.0:9000->9000/tcp");
    }
    assert!(entries.is_empty());
    published(&mut entries, "172.17.0.1", "mirror.local:5000/portainer/portainer-ee:2",
              "0.0.0.0:19000->9000/tcp, [::]:19000->9000/tcp, 8000/tcp, 10.0.0.3:8443->9443/tcp");
    assert_eq!(entries.len(), 2);
    assert!(entries.contains("http://172.17.0.1:19000"));
    assert!(entries.contains("https://10.0.0.3:8443"));
}
