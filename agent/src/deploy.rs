//! Only Docker operations have a protocol. Never interpret an incoming shell program.
use crate::host;
use anyhow::{ensure, Context, Result};
use serde_json::{json, Value};
use std::{process::Stdio, time::Duration};
use tokio::{io::AsyncWriteExt, time::timeout};

pub fn status(msg: &Value, status: &str, reason: &str) -> Value {
    let mut result = json!({"type":"deploy_result","task_id":msg["task_id"],"target_name":msg["target_name"],
        "status":status,"message":reason,"result":{"success":status=="completed","message":reason}});
    if let Some(id) = msg["deploy_task_id"].as_str() {
        result["deploy_task_id"] = json!(id);
    }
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
    let mut out = String::new();
    let mut rest = s;
    while let Some((prefix, body)) = rest.split_once("{{") {
        out.push_str(prefix);
        let (raw, tail) = body.split_once("}}").context("模板变量缺失")?;
        let key = raw.trim();
        // Docker --format uses Go templates. Leave these expressions for Docker.
        if key.starts_with('.')
            || matches!(key, "else" | "end")
            || ["if .", "with .", "range .", "json .", "println ."]
                .iter()
                .any(|p| key.starts_with(p))
        {
            out.push_str("{{");
            out.push_str(raw);
            out.push_str("}}");
        } else {
            let value = ctx
                .get(key)
                .or_else(|| key.split('.').try_fold(ctx, |v, k| v.get(k)))
                .context("模板变量缺失")?;
            match value {
                Value::String(v) => out.push_str(v),
                Value::Number(_) | Value::Bool(_) => out.push_str(&value.to_string()),
                _ => anyhow::bail!("模板变量无效"),
            }
        }
        rest = tail;
    }
    out.push_str(rest);
    ensure!(!out.contains('\0'), "模板变量无效");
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
    let args = match args.as_slice() {
        [docker, run, tail @ ..] if docker == "docker" && run == "run" && !tail.is_empty() => {
            &args[1..]
        }
        // The server's CommandAdapter strips the docker run prefix.
        [first, ..] if first.starts_with('-') => &args[..],
        _ => anyhow::bail!("仅支持 docker run"),
    };
    ensure!(
        !args
            .iter()
            .any(|s| matches!(s.as_str(), ";" | "&&" | "||" | "|" | ">" | "<")),
        "不支持复合命令"
    );
    let mut result = Vec::new();
    if args[0] != "run" {
        result.push("run".to_owned());
    }
    result.extend_from_slice(args);
    Ok(result)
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
        } else if let Some(project) = c["project_name"].as_str().or(c["compose_project"].as_str()) {
            render(project, ctx)?
        } else if let Some(app) = c["app_name"]
            .as_str()
            .or(ctx["app"]["name"].as_str())
            .filter(|s| !s.is_empty())
        {
            app.to_ascii_lowercase()
                .chars()
                .map(|ch| if ch.is_ascii_alphanumeric() { ch } else { '-' })
                .collect()
        } else {
            "app2docker-deploy".into()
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
        for value in shell_words::split(cmd)? {
            args.push(render(&value, ctx)?);
        }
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
    let strategy = c["redeploy_strategy"].as_str().unwrap_or("update_existing");
    let recreate = c["redeploy"] == true && strategy == "remove_and_redeploy";
    ensure!(
        matches!(strategy, "update_existing" | "remove_and_redeploy"),
        "未知重新发布策略"
    );
    ensure!(
        !recreate || (compose(c) && c["compose_mode"] != "docker-stack"),
        "仅支持 Compose 强制重建"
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
    ensure!(
        matches!(
            c["compose_mode"].as_str(),
            None | Some("docker-compose" | "docker-stack")
        ),
        "未知 Compose 模式"
    );
    let args = if c["compose_mode"] == "docker-stack" {
        vec!["stack", "deploy", "-c", "-", &name]
    } else {
        let command = c["command"].as_str().unwrap_or("").trim();
        ensure!(
            matches!(command, "" | "-d" | "up" | "up -d" | "up --detach"),
            "不支持的 Compose 命令"
        );
        let mut args = vec!["compose", "-p", &name, "-f", "-", "up", "-d"];
        if recreate {
            args.push("--force-recreate");
        }
        args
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
fn operations(msg: &Value) -> Result<Vec<Operation>> {
    let c = config(msg);
    let ctx = &msg["context"];
    let operations = if let Some(steps) = c["steps"].as_array() {
        ensure!(!steps.is_empty(), "缺少步骤");
        steps
            .iter()
            .map(|step| {
                let mut cfg = step.clone();
                ensure!(cfg.is_object(), "步骤格式无效");
                for key in ["redeploy", "redeploy_strategy"] {
                    if cfg.get(key).is_none() && c.get(key).is_some() {
                        cfg[key] = c[key].clone();
                    }
                }
                plan(&cfg, ctx)
            })
            .collect::<Result<Vec<_>>>()?
    } else {
        vec![plan(c, ctx)?]
    };
    Ok(operations)
}

/// Parse only. Never log arguments, sign in to a registry or invoke Docker.
pub fn validate(msg: &Value) -> Result<usize> {
    Ok(operations(msg)?.len())
}

async fn perform(msg: &Value) -> Result<()> {
    let operations = operations(msg)?;
    let ctx = &msg["context"];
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

    #[test]
    fn adapter_argv_and_go_templates() {
        let ctx = json!({"app":{"name":"service"}});
        let c = json!({"deploy_mode":"docker_run","command":"-d --name api -e KEY='a b' app:v2 --format '{{.Name}} {{if .Active}}yes{{else}}no{{end}}'"});
        let args = run_args(&c, &ctx).unwrap();
        let go = "{{range .Spec.Items}}{{println .}}{{end}}";
        assert_eq!(render(go, &ctx).unwrap(), go);
        assert_eq!(args[0], "run");
        assert_eq!(args[5], "KEY=a b");
        assert_eq!(args[8], "{{.Name}} {{if .Active}}yes{{else}}no{{end}}");
        assert_eq!(render("{{ app.name }}", &ctx).unwrap(), "service");
        assert_eq!(target(&c, &ctx).unwrap(), "api");
        assert!(render("{{unknown}}", &ctx).is_err());
        assert!(split_command("-d app && echo second").is_err());
        assert!(split_command("docker run").is_err());
        let msg = json!({"deploy_task_id":"one:two","task_id":"one","target_name":"two"});
        assert_eq!(
            status(&msg, "failed", "disabled")["deploy_task_id"],
            "one:two"
        );
    }

    #[test]
    fn preview_validates_all_steps_before_execution() {
        let mut msg = json!({"deploy_config":{"redeploy":true, "steps":[
            {"type":"docker_compose","compose_content":"services: {}","command":"up -d","redeploy_strategy":"remove_and_redeploy"},
            {"command":"docker run --rm image"}
        ]},"context":{"app":{"name":"API_Test"}}});
        let ops = operations(&msg).unwrap();
        assert_eq!(ops.len(), 2);
        assert_eq!(
            ops[0].args,
            [
                "compose",
                "-p",
                "api-test",
                "-f",
                "-",
                "up",
                "-d",
                "--force-recreate"
            ]
        );
        msg["deploy_config"]["steps"][1]["redeploy_strategy"] = json!("remove_and_redeploy");
        assert!(validate(&msg).is_err());
        msg["deploy_config"]["steps"][0]["command"] = json!("down");
        assert!(validate(&msg).is_err());
        assert!(validate(&json!({"deploy_config":{"steps":[]}})).is_err());
    }
}
