use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{fs, time::Duration};
use tokio::{process::Command, time::timeout};

pub fn docker() -> Command {
    let mut c = Command::new("docker");
    c.kill_on_drop(true)
        .env_remove("AGENT_TOKEN")
        .env_remove("AGENT_SECRET_KEY");
    c
}

pub async fn output(args: &[&str]) -> Option<String> {
    let result = timeout(Duration::from_secs(6), docker().args(args).output())
        .await
        .ok()?
        .ok()?;
    if !result.status.success() {
        return None;
    }
    Some(String::from_utf8_lossy(&result.stdout).trim().to_owned())
}

fn file(path: &str) -> Option<String> {
    fs::read_to_string(path)
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|v| !v.is_empty())
}

pub async fn identity() -> Option<String> {
    let id = output(&["info", "--format", "{{.ID}}"])
        .await
        .filter(|s| !s.is_empty() && s != "<no value>")
        .or_else(|| file("/etc/machine-id"))?;
    Some(format!("{:x}", Sha256::digest(id.as_bytes()))[..32].to_owned())
}

fn cpu() -> Option<(u64, u64)> {
    let text = file("/proc/stat")?;
    let values: Vec<u64> = text
        .lines()
        .next()?
        .split_whitespace()
        .skip(1)
        .take(8)
        .filter_map(|v| v.parse().ok())
        .collect();
    Some((values.iter().sum(), *values.get(3)? + *values.get(4)?))
}

fn host_info(enabled: bool) -> Value {
    let mut data = json!({"hostname":file("/proc/sys/kernel/hostname"),"os":"Linux",
        "os_version":file("/proc/sys/kernel/osrelease"),"arch":std::env::consts::ARCH,
        "cpu_count":std::thread::available_parallelism().map(usize::from).unwrap_or(1),
        "agent_version":crate::VERSION,"agent_runtime":"rust","deploy_enabled":enabled});
    if let Some(mem) = file("/proc/meminfo") {
        let bytes = |label: &str| -> Option<u64> {
            Some(
                mem.lines()
                    .find(|l| l.starts_with(label))?
                    .split_whitespace()
                    .nth(1)?
                    .parse::<u64>()
                    .ok()?
                    * 1024,
            )
        };
        if let (Some(total), Some(avail)) = (bytes("MemTotal:"), bytes("MemAvailable:")) {
            data["memory_total"] = json!(total);
            data["memory_available"] = json!(avail);
            data["memory_percent"] =
                json!(100.0 * total.saturating_sub(avail) as f64 / total.max(1) as f64);
        }
    }
    data
}

pub async fn snapshot(enabled: bool) -> Value {
    let mut host = host_info(enabled);
    let start = cpu();
    let (raw, compose, df, _) = tokio::join!(
        output(&["info", "--format", "{{json .}}"]),
        output(&["compose", "version", "--short"]),
        timeout(
            Duration::from_secs(3),
            Command::new("df")
                .args(["-Pk", "/"])
                .kill_on_drop(true)
                .output()
        ),
        tokio::time::sleep(Duration::from_millis(200))
    );
    if let (Some((before, idle)), Some((after, rest))) = (start, cpu()) {
        let total = after.saturating_sub(before).max(1);
        host["cpu_percent"] =
            json!(100.0 * total.saturating_sub(rest.saturating_sub(idle)) as f64 / total as f64);
    }
    if let Ok(Ok(result)) = df {
        let line = String::from_utf8_lossy(&result.stdout);
        let fields: Vec<_> = line
            .lines()
            .last()
            .unwrap_or_default()
            .split_whitespace()
            .collect();
        if fields.len() >= 5 {
            let parse = |i: usize| fields[i].parse::<u64>().unwrap_or(0).saturating_mul(1024);
            host["disk_total"] = json!(parse(1));
            host["disk_free"] = json!(parse(3));
            host["disk_percent"] =
                json!(fields[4].trim_end_matches('%').parse::<u64>().unwrap_or(0));
        }
    }
    let mut docker =
        json!({"compose_supported":compose.is_some(),"compose_version":compose,"connected":false});
    if let Some(summary) = raw.and_then(|s| serde_json::from_str::<Value>(&s).ok()) {
        let swarm = &summary["Swarm"]["LocalNodeState"];
        docker["connected"] = json!(true);
        docker["version"] = summary["ServerVersion"].clone();
        docker["images"] = summary["Images"].clone();
        docker["containers"] = summary["ContainersRunning"].clone();
        docker["swarm_mode"] = swarm.clone();
        docker["stack_supported"] = json!(swarm == "active");
    }
    json!({"host_info":host,"docker_info":docker})
}
