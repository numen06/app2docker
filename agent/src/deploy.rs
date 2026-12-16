//! Only Docker operations have a protocol. Never interpret an incoming shell program.
use crate::host;
use anyhow::{ensure, Context, Result};
use serde_json::{json, Value};
use std::{process::Stdio, time::Duration};
use tokio::{io::AsyncWriteExt, time::timeout};

pub fn status(msg: &Value, status: &str, reason: &str) -> Value {
    let mut result = json!({"type":"deploy_result","task_id":msg["task_id"],"target_name":msg["target_name"],
        "status":status,"message":reason,"result":{"success":status=="completed","message":reason}});
    if status == "failed" {
        result["error"] = json!(reason)
    }
    result
}

pub fn check_failure(msg: &Value, reason: &str) -> Value {
    json!({"type":"check_deploy_result","check_id":msg["check_id"],"success":false,"checked":false,
           "exists":false,"running":false,"message":reason})
}

fn render(s: &str, ctx: &Value) -> Result<String> {
    let mut out = s.to_owned();
    if let Some(obj) = ctx.as_object() {
        for (key, value) in obj {
            if value.is_string() || value.is_number() || value.is_boolean() {
                let replacement = value
                    .as_str()
                    .map(str::to_string)
                    .unwrap_or_else(|| value.to_string());
                out = out
                    .replace(&format!("{{{{ {key} }}}}"), &replacement)
                    .replace(&format!("{{{{{key}}}}}"), &replacement);
            }
        }
    }
    ensure!(!out.contains("{{") && !out.contains('\0'), "模板变量缺失");
    Ok(out)
}

fn config(msg: &Value) -> &Value {
    let c = &msg["deploy_config"];
    c.get("docker").filter(|v| v.is_object()).unwrap_or(c)
}
fn compose(c: &Value) -> bool {
    c["deploy_mode"].as_str().or(c["type"].as_str()) == Some("docker_compose")
}
fn valid_name(name: &str) -> bool {
    !name.is_empty()
        && !name.starts_with('-')
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
}
fn split_command(s: &str) -> Result<Vec<String>> {
    let args = shell_words::split(&s.replace("\\\n", " "))?;
    ensure!(
        args.first().map(String::as_str) == Some("docker")
            && args.get(1).map(String::as_str) == Some("run"),
        "仅支持 docker run"
    );
    ensure!(
        !args
            .iter()
            .any(|s| matches!(s.as_str(), ";" | "&&" | "||" | "|" | ">" | "<")),
        "不支持复合命令"
    );
    Ok(args.into_iter().skip(1).collect())
}
fn target(c: &Value, ctx: &Value) -> Result<String> {
    let name = if compose(c) {
        if c["compose_mode"] == "docker-stack" {
            if let Some(s) = c["stack_name"].as_str() {
                render(s, ctx)?
            } else {
                let app = ctx["app"]["name"].as_str().unwrap_or("app");
                let id = ctx["task_id"].as_str().context("缺少任务 ID")?;
                format!("{app}-{id}")
                    .to_lowercase()
                    .chars()
                    .map(|x| if x.is_ascii_alphanumeric() { x } else { '-' })
                    .collect()
            }
        } else {
            render(
                c["project_name"]
                    .as_str()
                    .or(c["compose_project"].as_str())
                    .unwrap_or("app2docker-deploy"),
                ctx,
            )?
        }
    } else if let Some(s) = c["container_name"].as_str().filter(|s| !s.is_empty()) {
        render(s, ctx)?
    } else {
        let args = split_command(c["command"].as_str().context("缺少容器名称")?)?;
        let value = args
            .iter()
            .find_map(|s| s.strip_prefix("--name="))
            .or_else(|| {
                args.windows(2)
                    .find(|p| p[0] == "--name")
                    .map(|p| p[1].as_str())
            })
            .context("缺少容器名称")?;
        render(value, ctx)?
    };
    ensure!(valid_name(&name), "名称无效");
    Ok(name)
}

pub async fn check(msg: &Value) -> Value {
    let c = config(msg);
    if c["steps"].is_array() {
        return check_failure(msg, "多步骤任务需单独检查");
    }
    let Ok(name) = target(c, &msg["context"]) else {
        return check_failure(msg, "无法解析目标名称");
    };
    let (exists, running) = if compose(c) && c["compose_mode"] == "docker-stack" {
        let Some(lines) =
            host::output(&["stack", "services", &name, "--format", "{{.Replicas}}"]).await
        else {
            return check_failure(msg, "无法读取 Stack 状态");
        };
        (
            !lines.is_empty(),
            lines
                .lines()
                .all(|s| s.split_once('/').is_some_and(|(a, b)| a == b && a != "0")),
        )
    } else {
        let filter = if compose(c) {
            format!("label=com.docker.compose.project={name}")
        } else {
            format!("name=^/{name}$")
        };
        let Some(lines) = host::output(&[
            "ps",
            "-a",
            "--filter",
            &filter,
            "--format",
            "{{.Names}} {{.State}}",
        ])
        .await
        else {
            return check_failure(msg, "Docker 状态读取失败");
        };
        let states: Vec<_> = lines
            .lines()
            .filter_map(|s| s.split_once(' '))
            .filter(|(n, _)| compose(c) || *n == name)
            .collect();
        (
            !states.is_empty(),
            states.iter().all(|(_, s)| *s == "running"),
        )
    };
    let ok = exists && running;
    json!({"type":"check_deploy_result","check_id":msg["check_id"],"success":ok,"checked":true,
        "exists":exists,"running":ok,"message":if ok{"运行中"}else if exists{"未全部运行"}else{"未找到目标"}})
}

fn run_args(c: &Value, ctx: &Value) -> Result<Vec<String>> {
    if c["image_template"].as_str().unwrap_or("").is_empty() {
        return split_command(c["command"].as_str().context("缺少 Docker 命令")?)?
            .iter()
            .map(|v| render(v, ctx))
            .collect();
    }
    let mut args = vec!["run".into(), "-d".into()];
    if c["container_name"].is_string() {
        args.extend(["--name".into(), target(c, ctx)?]);
    }
    if let Some(policy) = c["restart_policy"].as_str() {
        args.extend(["--restart".into(), policy.to_owned()]);
    }
    for (key, flag) in [("ports", "-p"), ("env", "-e"), ("volumes", "-v")] {
        if let Some(values) = c[key].as_array() {
            for v in values {
                args.extend([
                    flag.to_owned(),
                    render(v.as_str().context("列表项格式错误")?, ctx)?,
                ]);
            }
        }
    }
    let image = render(c["image_template"].as_str().unwrap(), ctx)?;
    ensure!(!image.is_empty() && !image.starts_with('-'), "镜像无效");
    args.push(image);
    if let Some(cmd) = c["command"].as_str() {
        args.extend(shell_words::split(cmd)?);
    }
    if let Some(cmd) = c["command"].as_array() {
        for arg in cmd {
            args.push(render(arg.as_str().context("参数无效")?, ctx)?);
        }
    }
    Ok(args)
}

struct Operation {
    args: Vec<String>,
    stdin: Option<String>,
}
fn plan(c: &Value, ctx: &Value) -> Result<Operation> {
    ensure!(
        c["redeploy_strategy"] != "delete_recreate",
        "不支持强制删除"
    );
    if !compose(c) {
        ensure!(
            c["deploy_mode"]
                .as_str()
                .or(c["type"].as_str())
                .unwrap_or("docker_run")
                == "docker_run",
            "未知部署模式"
        );
        return Ok(Operation {
            args: run_args(c, ctx)?,
            stdin: None,
        });
    }
    let name = target(c, ctx)?;
    let input = render(
        c["compose_content"].as_str().context("缺少 Compose 内容")?,
        ctx,
    )?;
    ensure!(!input.trim().is_empty(), "Compose 为空");
    let args = if c["compose_mode"] == "docker-stack" {
        vec!["stack", "deploy", "-c", "-", &name]
    } else {
        vec!["compose", "-p", &name, "-f", "-", "up", "-d"]
    }
    .into_iter()
    .map(str::to_string)
    .collect();
    Ok(Operation {
        args,
        stdin: Some(input),
    })
}

async fn apply(op: Operation, dir: Option<&std::path::Path>) -> Result<()> {
    let mut command = host::docker();
    if let Some(path) = dir {
        command.env("DOCKER_CONFIG", path);
    }
    let mut child = command
        .args(&op.args)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?;
    if let Some(mut input) = child.stdin.take() {
        if let Some(text) = op.stdin {
            input.write_all(text.as_bytes()).await?;
        }
    }
    ensure!(child.wait().await?.success(), "Docker 命令失败");
    Ok(())
}

struct CredDir(std::path::PathBuf);
impl Drop for CredDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
async fn login(auth: &Value) -> Result<Option<CredDir>> {
    use std::{
        os::unix::fs::DirBuilderExt,
        sync::atomic::{AtomicU64, Ordering},
    };
    static IDX: AtomicU64 = AtomicU64::new(0);
    if auth.is_null() || auth.as_object().is_some_and(|v| v.is_empty()) {
        return Ok(None);
    }
    let registry = auth["registry"].as_str().context("缺少仓库")?;
    ensure!(!registry.starts_with('-'), "仓库格式错误");
    let username = auth["username"].as_str().context("缺少用户名")?;
    let password = auth["password"].as_str().context("缺少口令")?;
    let path = std::env::temp_dir().join(format!(
        "a2d-login-{}-{}",
        std::process::id(),
        IDX.fetch_add(1, Ordering::Relaxed)
    ));
    std::fs::DirBuilder::new().mode(0o700).create(&path)?;
    let temp = CredDir(path);
    let args = vec![
        "login",
        "--username",
        username,
        "--password-stdin",
        registry,
    ]
    .into_iter()
    .map(str::to_owned)
    .collect();
    apply(
        Operation {
            args,
            stdin: Some(password.to_owned()),
        },
        Some(&temp.0),
    )
    .await?;
    Ok(Some(temp))
}
async fn perform(msg: &Value) -> Result<()> {
    let c = config(msg);
    let ctx = &msg["context"];
    let operations = if let Some(steps) = c["steps"].as_array() {
        ensure!(!steps.is_empty(), "缺少步骤");
        steps
            .iter()
            .map(|s| plan(s, ctx))
            .collect::<Result<Vec<_>>>()?
    } else {
        vec![plan(c, ctx)?]
    };
    let credentials = login(msg.get("registry_auth").unwrap_or(&ctx["registry_auth"])).await?;
    for op in operations {
        apply(op, credentials.as_ref().map(|d| d.0.as_path())).await?;
    }
    Ok(())
}
pub async fn execute(msg: &Value) -> Value {
    match timeout(Duration::from_secs(900), perform(msg)).await {
        Ok(Ok(())) => status(msg, "completed", "部署完成"),
        Ok(Err(_)) => status(msg, "failed", "Docker 执行失败或配置不支持，请检查目标主机"),
        Err(_) => status(msg, "failed", "Docker 执行超时"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn render_args_without_shell() {
        let c = json!({"command":"docker run --name=demo 'app:{{ tag }}'"});
        assert_eq!(target(&c, &json!({})).unwrap(), "demo");
        assert_eq!(
            run_args(&c, &json!({"tag":"hello world"}))
                .unwrap()
                .last()
                .unwrap(),
            "app:hello world"
        );
        assert!(split_command("docker run app && echo test").is_err());
        assert!(split_command("bash -c anything").is_err());
        assert!(target(&json!({"container_name":"--help"}), &json!({})).is_err());
    }
    #[test]
    fn compose_stdin() {
        let op=plan(&json!({"type":"docker_compose","compose_content":"services: {}","project_name":"demo"}),&json!({})).unwrap();
        assert_eq!(op.args, ["compose", "-p", "demo", "-f", "-", "up", "-d"]);
        assert_eq!(op.stdin.as_deref(), Some("services: {}"));
    }
}
