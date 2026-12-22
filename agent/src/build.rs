// A build connection can only run a single Docker build at a time.
// No deployment commands, registry login, host paths or arbitrary CLI options.
use super::*;
use std::process::Stdio;
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpStream,
    process::Command,
};
use tokio_tungstenite::{MaybeTlsStream, WebSocketStream};

type Socket = WebSocketStream<MaybeTlsStream<TcpStream>>;

fn build_command(job: &Value) -> Result<Command> {
    let file = job["dockerfile"].as_str().context("missing Dockerfile")?;
    ensure!(!file.starts_with('/') && !file.split('/').any(|s| s == ".."), "invalid path");
    let mut cmd = Command::new("docker");
    cmd.args(["buildx", "build", "--progress=plain", "--output=type=docker,dest=-",
              "--provenance=false", "--file", file]);
    if job["no_cache"] == true {
        cmd.arg("--no-cache");
    }
    if job["pull"] == true {
        cmd.arg("--pull");
    }
    for (key, option) in [("platform", "--platform"), ("target", "--target")] {
        if let Some(value) = job[key].as_str() {
            cmd.arg(option).arg(value);
        }
    }
    if let Some(args) = job["args"].as_object() {
        for (name, value) in args {
            ensure!(!name.is_empty() && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_'), "invalid build arg");
            if name == "BUILDKIT_CACHE_MOUNT_NS" {
                let token = value.as_str().and_then(|v| v.strip_prefix("a2d-")).context("cache namespace")?;
                ensure!(token.len() == 32 && token.bytes().all(|b| b.is_ascii_hexdigit()), "invalid cache namespace");
            }
            cmd.arg("--build-arg").arg(format!("{name}={}", value.as_str().context("invalid value")?));
        }
    }
    cmd.arg("-").env_clear().env("PATH", env::var("PATH")?).env("HOME", "/tmp")
        .kill_on_drop(true).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());
    Ok(cmd)
}

async fn execute(ws: &mut Socket, job: &Value) -> Result<()> {
    let mut child = build_command(job)?.spawn()?;
    let mut input = child.stdin.take();
    let mut output = child.stdout.take().context("stdout")?;
    let mut logs = child.stderr.take().context("stderr")?;
    let mut log = [0; 8192];
    let mut data = vec![0; 256 * 1024];
    let (mut sending, mut reading, mut logging) = (true, true, true);
    while reading || logging {
        tokio::select! {
            packet = ws.next() => match packet.context("closed")?? {
                Message::Binary(bytes) if sending => input.as_mut().context("stdin")?.write_all(&bytes).await?,
                Message::Text(t) if sending && t == "end" => {
                    drop(input.take());
                    sending = false;
                }
                Message::Ping(_) => ws.flush().await?,
                Message::Pong(_) => (),
                _ => bail!("build cancelled"),
            },
            n = logs.read(&mut log), if logging => {
                let n = n?;
                logging = n > 0;
                if logging {
                    let text = String::from_utf8_lossy(&log[..n]);
                    ws.send(Message::Text(json!({"log":text}).to_string().into())).await?;
                }
            },
            n = output.read(&mut data), if reading => {
                let n = n?;
                reading = n > 0;
                if reading {
                    ws.send(Message::Binary(data[..n].to_vec().into())).await?;
                }
            }
        }
    }
    ensure!(child.wait().await?.success() && !sending, "build failed");
    Ok(())
}

async fn session(cfg: &Config) -> Result<()> {
    let (mut ws, _) = timeout(Duration::from_secs(15), connect_async(cfg.request()?)).await??;
    let mut beat = interval(Duration::from_secs(25));
    beat.set_missed_tick_behavior(MissedTickBehavior::Skip);
    loop {
        tokio::select! {
            _ = beat.tick() => {
                let mut status = host::snapshot(false).await;
                status["host_info"]["buildkit_cache"] = json!(1);
                ws.send(Message::Text(status.to_string().into())).await?;
            }
            frame = ws.next() => match frame.context("closed")?? {
                Message::Ping(_) => ws.flush().await?,
                Message::Pong(_) => (),
                Message::Text(text) => {
                    let job: Value = serde_json::from_str(&text)?;
                    ensure!(job["type"] == "build", "unexpected request");
                    let result = timeout(Duration::from_secs(3600), execute(&mut ws, &job)).await?;
                    ws.send(Message::Text(json!({"success":result.is_ok()}).to_string().into())).await?;
                    result?;
                    beat.reset_immediately();
                }
                _ => bail!("closed"),
            }
        }
    }
}

pub async fn serve(mut cfg: Config) -> Result<()> {
    ensure!(!cfg.deploy && cfg.secret.is_none() && cfg.headers, "构建节点需要独立令牌，且必须关闭部署");
    let path = cfg.endpoint.path().trim_end_matches("/agent").to_owned();
    cfg.endpoint.set_path(&format!("{path}/build-worker"));
    loop {
        if session(&cfg).await.is_err() {
            eprintln!("构建通道中断，5 秒后重试");
        }
        tokio::time::sleep(Duration::from_secs(5)).await;
    }
}

#[test]
fn rejects_out_of_context_paths() {
    assert!(build_command(&json!({"dockerfile":"../Dockerfile"})).is_err());
    assert!(build_command(&json!({"dockerfile":"app/Dockerfile"})).is_ok());
}

#[test]
fn cache_namespace_and_single_build_bypass() {
    let mut job = json!({"dockerfile":"Dockerfile","no_cache":true,
        "args":{"BUILDKIT_CACHE_MOUNT_NS":"a2d-0123456789abcdef0123456789abcdef"}});
    let cmd = build_command(&job).unwrap();
    let args: Vec<_> = cmd.as_std().get_args().collect();
    assert!(args.iter().any(|&a| a == "--no-cache"));
    assert!(args.iter().any(|&a| a == "BUILDKIT_CACHE_MOUNT_NS=a2d-0123456789abcdef0123456789abcdef"));
    job["args"]["BUILDKIT_CACHE_MOUNT_NS"] = json!("shared");
    assert!(build_command(&job).is_err());
}
