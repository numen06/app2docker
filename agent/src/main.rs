mod build;
mod control;
mod deploy;
mod host;

use anyhow::{bail, ensure, Context, Result};
use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value};
use std::{
    collections::VecDeque,
    env,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use tokio::{
    sync::{mpsc, watch},
    time::{interval, timeout, MissedTickBehavior},
};
use tokio_tungstenite::{
    connect_async,
    tungstenite::{client::IntoClientRequest, Message},
};
use url::Url;

const VERSION: &str = env!("CARGO_PKG_VERSION");
#[derive(Clone)]
struct Config {
    endpoint: Url,
    secret: Option<String>,
    token: String,
    deploy: bool,
    headers: bool,
}

fn setting(name: &str) -> Option<String> {
    env::var(name).ok().filter(|s| !s.trim().is_empty())
}

fn endpoint(server: &str) -> Result<Url> {
    let mut url = Url::parse(server)?;
    ensure!(
        url.host().is_some()
            && url.username().is_empty()
            && url.password().is_none()
            && url.query().is_none()
            && url.fragment().is_none(),
        "SERVER_URL 格式错误"
    );
    let scheme = match url.scheme() {
        "ws" | "http" => "ws",
        "wss" | "https" => "wss",
        _ => bail!("SERVER_URL 协议无效"),
    };
    url.set_scheme(scheme)
        .map_err(|_| anyhow::anyhow!("协议转换失败"))?;
    url.set_path(&format!(
        "{}/api/ws/agent",
        url.path().trim_end_matches('/')
    ));
    Ok(url)
}

impl Config {
    async fn load() -> Result<Self> {
        let endpoint =
            endpoint(&setting("SERVER_URL").unwrap_or_else(|| "http://127.0.0.1:8000".into()))?;
        let secret = setting("AGENT_SECRET_KEY");
        let token = match setting("AGENT_TOKEN") {
            Some(id) => id,
            None if secret.is_some() => host::identity()
                .await
                .context("无法获取稳定主机标识，请指定 AGENT_TOKEN")?,
            _ => bail!("缺少 AGENT_SECRET_KEY 或 AGENT_TOKEN"),
        };
        Ok(Self {
            endpoint,
            secret,
            token,
            deploy: setting("AGENT_ALLOW_DEPLOY").as_deref() == Some("1"),
            headers: setting("AGENT_AUTH_HEADERS").as_deref() == Some("1"),
        })
    }

    fn request(&self) -> Result<tokio_tungstenite::tungstenite::http::Request<()>> {
        let mut url = self.endpoint.clone();
        let mut auth = vec![];
        if let Some(key) = &self.secret {
            auth.push(("secret_key", "x-app2docker-secret", key));
            auth.push(("agent_token", "x-app2docker-agent", &self.token));
        } else {
            auth.push(("token", "x-app2docker-token", &self.token));
        }
        if !self.headers {
            for (name, _, v) in &auth {
                url.query_pairs_mut().append_pair(name, v);
            }
        }
        let mut req = url.as_str().into_client_request()?;
        if self.headers {
            for (_, name, v) in auth {
                let mut value = v.parse::<tokio_tungstenite::tungstenite::http::HeaderValue>()?;
                value.set_sensitive(true);
                req.headers_mut().insert(name, value);
            }
        }
        Ok(req)
    }

    fn report(&self, kind: &str, metrics: &Value) -> Value {
        let mut msg = metrics.clone();
        msg["type"] = json!(kind);
        msg["timestamp"] = json!(SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs());
        if self.secret.is_some() {
            msg["agent_token"] = json!(self.token);
        }
        msg
    }
}

async fn session(
    cfg: &Config,
    metrics: &watch::Receiver<Value>,
    seen: &mut VecDeque<(String, String)>,
) -> Result<()> {
    let (socket, _) = timeout(Duration::from_secs(15), connect_async(cfg.request()?)).await??;
    let (mut tx, mut rx) = socket.split();
    let (reply, mut results) = mpsc::channel::<Value>(16);
    let mut jobs = tokio::task::JoinSet::new();
    let mut approved = false;
    let mut beat = interval(Duration::from_secs(30));
    beat.set_missed_tick_behavior(MissedTickBehavior::Skip);
    beat.tick().await;
    let mut last = tokio::time::Instant::now();
    let report = cfg.report("host_info", &metrics.borrow());
    tx.send(Message::Text(report.to_string().into())).await?;
    loop {
        let data = tokio::select! {
            Some(msg)=results.recv()=>msg,
            _=beat.tick()=>{
                ensure!(last.elapsed()<Duration::from_secs(95),"服务端心跳超时");
                cfg.report("heartbeat",&metrics.borrow())
            }
            Some(_)=jobs.join_next()=>continue,
            frame=rx.next()=>{
                let frame=frame.context("连接关闭")??;
                last=tokio::time::Instant::now();
                let text=match frame{
                    Message::Text(s)=>s,
                    Message::Ping(_)=>{tx.flush().await?; continue},
                    Message::Close(_)=>break,
                    _=>continue,
                };
                let msg:Value=serde_json::from_str(&text)?;
                match msg["type"].as_str().unwrap_or_default(){
                    "welcome"=>{approved=true;eprintln!("主机已连接");continue},
                    "pending"=>{approved=false;eprintln!("等待主机审批");continue},
                    // The server attaches permissions at handshake time. Reconnect as
                    // a known host instead of executing work over a pending session.
                    "approved" if !approved => {
                        tx.close().await?;
                        break;
                    },
                    "check_deploy" if approved=>{
                        let reply=reply.clone();
                        if jobs.len()>=8{deploy::check_failure(&msg,"主机忙")}else{
                            jobs.spawn(async move{let _=reply.send(deploy::check(&msg).await).await;});
                            continue
                        }
                    }
                    "deploy" if approved=>{
                        let key=(msg["task_id"].as_str().unwrap_or_default().to_string(),
                                 msg["target_name"].as_str().unwrap_or_default().to_string());
                        if !cfg.deploy {deploy::status(&msg,"failed","当前主机已关闭业务发布")}
                        else if key.0.is_empty() || jobs.len()>=8 {deploy::status(&msg,"failed","缺少任务 ID 或主机忙")}
                        else if seen.contains(&key){continue}
                        else{
                            if seen.len()>=256 {seen.pop_front();}
                            seen.push_back(key);
                            let started=deploy::status(&msg,"running","已开始");
                            let reply=reply.clone();
                            jobs.spawn(async move{
                                let result=deploy::execute(&msg).await;
                                let _=reply.send(result).await;
                            });
                            started
                        }
                    }
                    _=>continue,
                }
            }
        };
        timeout(
            Duration::from_secs(10),
            tx.send(Message::Text(data.to_string().into())),
        )
        .await??;
    }
    Ok(())
}

async fn serve(cfg: Config) -> Result<()> {
    let (purpose, mut mode) = watch::channel(setting("AGENT_PURPOSE").as_deref() == Some("build"));
    // The bundled client also reports inventory over its loopback connection.
    let builtin = setting("AGENT_BUILTIN").as_deref() == Some("1")
        && cfg.endpoint.host_str() == Some("127.0.0.1");
    if cfg.headers && cfg.secret.is_none() && (cfg.token.starts_with("join_") || builtin) {
        tokio::spawn(control::run(cfg.clone(), purpose.clone()));
    }
    let (metrics_tx, metrics) = watch::channel(host::snapshot(cfg.deploy).await);
    let enabled = cfg.deploy;
    tokio::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_secs(25)).await;
            if metrics_tx.send(host::snapshot(enabled).await).is_err() {
                break;
            }
        }
    });
    let mut seen = VecDeque::new();
    loop {
        let build_mode = *mode.borrow_and_update();
        tokio::select! {
            _ = mode.changed() => continue,
            result = async {
                if build_mode {
                    let mut worker = cfg.clone();
                    worker.deploy = false;
                    build::serve(worker).await
                } else {
                    session(&cfg, &metrics, &mut seen).await
                }
            } => {
                if result.is_err() { eprintln!("连接中断，5 秒后重试"); }
            }
        }
        tokio::select! {
            _ = mode.changed() => (),
            _ = tokio::time::sleep(Duration::from_secs(5)) => (),
        }
    }
}

#[tokio::main(flavor = "multi_thread", worker_threads = 2)]
async fn main() -> Result<()> {
    // WSS needs a process-wide provider before any of the agent channels connect.
    rustls::crypto::ring::default_provider().install_default()
        .map_err(|_| anyhow::anyhow!("TLS provider already initialized"))?;
    if env::args().nth(1).as_deref() == Some("--version") {
        println!("app2docker-agent {VERSION}");
        return Ok(());
    }
    if env::args().nth(1).as_deref() == Some("--check-config") {
        use std::io::{self, BufRead};
        let mut failed = false;
        let mut any = false;
        for line in io::stdin().lock().lines() {
            any = true;
            let parsed = serde_json::from_str::<Value>(&line?).ok();
            match parsed.as_ref().and_then(|msg| deploy::validate(msg).ok()) {
                Some(steps) => println!("{}", json!({"valid":true,"steps":steps})),
                None => {
                    failed = true;
                    println!("{}", json!({"valid":false}));
                }
            }
        }
        ensure!(any && !failed, "存在不支持的配置");
        return Ok(());
    }
    let cfg = Config::load().await?;
    eprintln!("App2Docker Rust Agent {VERSION} · deploy={}", cfg.deploy);
    let mut terminate = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())?;
    tokio::select! {r=serve(cfg)=>r,_=terminate.recv()=>Ok(()),_=tokio::signal::ctrl_c()=>Ok(())}
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn old_and_new_auth() {
        let mut cfg = Config {
            endpoint: endpoint("https://host/prefix/").unwrap(),
            secret: Some("a&b".into()),
            token: "abc".into(),
            deploy: false,
            headers: false,
        };
        assert_eq!(
            cfg.request().unwrap().uri().to_string(),
            "wss://host/prefix/api/ws/agent?secret_key=a%26b&agent_token=abc"
        );
        cfg.secret = None;
        cfg.headers = true;
        let req = cfg.request().unwrap();
        assert!(req.uri().query().is_none());
        assert_eq!(req.headers()["x-app2docker-token"], "abc");
        assert!(cfg
            .report("heartbeat", &json!({}))
            .get("agent_token")
            .is_none());
        assert!(endpoint("http://user:pass@host").is_err());
    }
}
