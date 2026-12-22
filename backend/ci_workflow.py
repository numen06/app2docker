"""Strict, side-effect-free Actions subset. No dynamic action downloads."""
from contextlib import nullcontext
import hashlib
import re

import yaml


class NotTriggered(ValueError):
    pass


class Mapping(dict):
    pass


class Loader(yaml.BaseLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError(f"第 {self.peek_event().start_mark.line + 1} 行不支持别名")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        result = Mapping()
        result.line = node.start_mark.line + 1
        for key, value in node.value:
            if not isinstance(key, yaml.ScalarNode) or key.value in result:
                raise yaml.YAMLError(f"第 {key.start_mark.line + 1} 行字段重复或无效")
            result[key.value] = self.construct_object(value)
        return result


def check(condition, message):
    if not condition:
        raise ValueError(message)


def fields(block, allowed):
    check(isinstance(block, dict), "需要映射")
    extra = block.keys() - set(allowed.split())
    check(not extra, "不支持字段 " + ", ".join(sorted(extra)))


def strings(value):
    items = value if isinstance(value, list) else [value]
    check(all(isinstance(v, str) and v.strip() for v in items), "需要字符串")
    return items


def safe_path(value):
    check(isinstance(value, str) and re.fullmatch(r"[\w./ -]{1,240}", value)
          and not value.startswith("-")
          and all(s not in ("", ".", "..") for s in value.rstrip("/").split("/")),
          "path 必须是工作区相对路径")
    return value.rstrip("/")


def matches(on, event, ref):
    if not isinstance(on, dict):
        on = dict.fromkeys(strings(on), {})
    fields(on, "push workflow_dispatch")
    check(on, "缺少 on")
    for name, params in on.items():
        fields({} if params == "" else params, "branches tags" if name == "push" else "")
    filters = on.get("push") or {}
    for key, patterns in filters.items():
        check(strings(patterns) and all(re.fullmatch(r"[\w./*?-]+", p) for p in strings(patterns)),
              "on.push." + key + " 只支持基础通配符")
    if event not in on:
        return False
    if event != "push" or not filters:
        return True
    kind = "tags" if ref.startswith("refs/tags/") else "branches"
    for pattern in strings(filters.get(kind, [])):
        regex = re.escape(pattern).replace(r"\*\*", "\0").replace(r"\*", "[^/]*")
        if re.fullmatch(regex.replace("\0", ".*").replace(r"\?", "[^/]"), ref.split("/", 2)[2]):
            return True
    return False


TOKEN = re.compile(r"'(?:[^']|'')*'|==|!=|&&|\|\||[!()]|(?:success|failure)\(\)|[\w.-]+")
CONTEXT = re.compile(r"github\.(?:ref|sha|event_name)|env\.[A-Za-z_]\w*|needs\.[\w-]+\.result")
OPEN = "$" + "{{"


def expression(src, ctx, needs, step=False):
    check(isinstance(src, str) and 0 < len(src) < 2048, "表达式为空或过长")
    src = src.strip()
    if src.startswith(OPEN) and src.endswith("}}"):
        src = src[3:-2].strip()
    parts, pos = [], 0
    while pos < len(src):
        token = TOKEN.match(src, pos)
        check(token, "不支持的表达式 " + src[pos:pos+40])
        parts.append(token.group())
        pos = token.end()
        while pos < len(src) and src[pos].isspace():
            pos += 1
    check(len(parts) < 128, "表达式过于复杂")
    parts.append("")
    index = 0

    def parse(level=0):
        nonlocal index
        token = parts[index]
        check(token, "缺少操作数")
        index += 1
        if token == "(":
            value = parse()
            check(parts[index] == ")", "缺少右括号")
            index += 1
        elif token == "!":
            value = not parse(4)
        elif token.startswith("'"):
            value = token[1:-1].replace("''", "'")
        elif token in ("true", "false"):
            value = token == "true"
        elif token in ("success()", "failure()"):
            value = ctx.get(token, False)
        else:
            check(CONTEXT.fullmatch(token), "不支持的表达式 " + token)
            check(step or not token.startswith("env."), "此处不允许 env")
            check(not token.startswith("needs.") or token.split(".")[1] in needs, "不是直接依赖")
            value = ctx.get(token, "")
        priority = {"||": 1, "&&": 2, "==": 3, "!=": 3}
        while priority.get(parts[index], 0) > level:
            op = parts[index]
            index += 1
            right = parse(priority[op])
            if op in ("==", "!="):
                check(type(value) is type(right), "不支持隐式类型转换")
                value = (str(value).casefold() == str(right).casefold()) == (op == "==")
            else:
                value = (value and right) if op == "&&" else (value or right)
        return value

    result = parse()
    check(not parts[index], "表达式有多余内容")
    return result, bool({"failure()", "success()"} & set(parts))


def enabled(condition, ctx, needs, step=False):
    result, status = expression(condition, ctx, needs, step)
    return bool(result) and (status or ctx["success()"])


def expand(value, ctx, needs, step):
    check(isinstance(value, str), "需要字符串")
    def replace(match):
        result, _ = expression(match[1], ctx, needs, step)
        return str(result).lower() if isinstance(result, bool) else str(result)
    result = re.sub(r"\$\{\{(.*?)\}\}", replace, value)
    check(OPEN not in result, "不支持嵌套或多行表达式")
    return result


SECRET_REF = re.compile(r"\$\{\{\s*secrets\.([A-Za-z_][A-Za-z0-9_-]{0,63})(?:\.(username|password|id|secret))?\s*\}\}")


def environment(obj, ctx, needs, parent=None):
    data = obj.get("env", {})
    check(isinstance(data, dict), "env 须为映射")
    env = dict(parent or {})
    for key, val in data.items():
        check(re.fullmatch("[a-zA-Z_][a-zA-Z0-9_]*", key) and not key.startswith(
            ("GITHUB_", "RUNNER_", "A2D_", "DOCKER_", "LD_", "FEIGE_"))
            and key not in ("PATH", "HOME", "BASH_ENV", "ENV", "CI"), "env 禁止设置 " + key)
        if isinstance(val, str) and SECRET_REF.fullmatch(val):
            check("uses" not in obj, "凭证只支持 run 步骤")
            env[key] = val
        else:
            env[key] = expand(val, ctx, needs, parent is not None)
    return env


def expand_jobs(jobs):
    """Expand supported Actions job matrices before validating runner labels and action arguments."""
    result, variants = {}, {}
    for name, original in jobs.items():
        check(re.fullmatch("[a-zA-Z_][a-zA-Z0-9_-]*", name), "job ID 无效")
        check(isinstance(original, dict), "job 须为映射")
        if "strategy" not in original:
            result[name] = original
            continue
        strategy = original["strategy"]
        fields(strategy, "matrix")
        matrix = strategy.get("matrix")
        check(isinstance(matrix, dict) and matrix, "strategy.matrix 不能为空")
        if "include" in matrix:
            fields(matrix, "include")
            rows = matrix["include"]
            check(isinstance(rows, list) and 1 <= len(rows) <= 16, "矩阵需要 1 至 16 项")
        else:
            check("exclude" not in matrix, "不支持 matrix.exclude")
            rows = [{}]
            for key, axis in matrix.items():
                check(isinstance(axis, list) and 1 <= len(axis) * len(rows) <= 16, "矩阵最多 16 种组合")
                rows = [{**row, key: val} for row in rows for val in axis]
        template = {k: v for k, v in original.items() if k != "strategy"}
        check("matrix." not in str(template.get("needs", "")) and "matrix." not in str(template.get("if", "")),
              "job 的 needs 和 if 不支持矩阵引用")
        ids = []
        for idx, row in enumerate(rows):
            check(isinstance(row, dict) and 1 <= len(row) <= 16, "矩阵项须为非空映射")
            for key, val in row.items():
                check(re.fullmatch(r"[A-Za-z_][\w-]*", key) and isinstance(val, str)
                      and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,95}", val), "矩阵变量无效")
            def render(value):
                if isinstance(value, dict):
                    return {k: render(v) for k, v in value.items()}
                if isinstance(value, list):
                    return [render(v) for v in value]
                def replace(match):
                    check(match[1] in row, "未定义的矩阵变量")
                    return row[match[1]]
                return re.sub(r"\$\{\{\s*matrix\.([\w-]+)\s*\}\}", replace, value)
            variant = f"{name}__{idx+1}"
            check(variant not in jobs and variant not in result, "矩阵 job 名称冲突")
            result[variant] = render(template)
            ids.append(variant)
        variants[name] = ids
    check(len(result) <= 32, "展开后最多 32 个 job")
    return result, variants


def compile_workflow(source, path, images, event, ref):
    location, field = 1, "workflow"
    try:
        check(len(source) <= 131072, "文件过大")
        doc = yaml.load(source, Loader=Loader)
        fields(doc, "name on jobs env")
        field = "on"
        matched = matches(doc.get("on"), event, ref)
        field = "env"
        environment(doc, {}, [])
        field = "jobs"
        jobs = doc.get("jobs")
        check(isinstance(jobs, dict) and 0 < len(jobs) <= 32, "需要 1 至 32 个 job")
        logical = set(jobs)
        jobs, variants = expand_jobs(jobs)
        order = []
        for name, job in jobs.items():
            field, location = f"jobs.{name}", getattr(job, "line", 1)
            check(re.fullmatch("[a-zA-Z_][a-zA-Z0-9_-]*", name), "job ID 无效")
            fields(job, "name needs runs-on container if env steps")
            needs = strings(job.get("needs", []))
            check(len(set(needs)) == len(needs) and set(needs) <= logical, "needs 依赖重复或不存在")
            job["needs"] = needs
            label = job.get("runs-on")
            check(isinstance(label, str) and label in images, "runs-on 未映射")
            image = job.get("container", label)
            if isinstance(image, dict):
                fields(image, "image")
                image = image.get("image")
            check(isinstance(image, str) and image in images, "container 未映射")
            job["image"] = images[image]
            expression(job.get("if", "true"), {}, needs)
            environment(job, {}, needs)
            steps = job.get("steps")
            check(isinstance(steps, list) and 0 < len(steps) <= 64, "需要 1 至 64 个 step")
            for i, step in enumerate(steps):
                field, location = f"jobs.{name}.steps[{i}]", getattr(step, "line", location)
                fields(step, "name if env run uses with")
                expression(step.get("if", "true"), {}, needs, True)
                environment(step, {}, needs, {})
                check(("run" in step) != ("uses" in step), "run 和 uses 必须二选一")
                if "run" in step:
                    check(isinstance(step["run"], str) and step["run"].strip() and "with" not in step,
                          "run 无效或带有 with")
                    expand(step["run"], {}, needs, True)
                    continue
                action, params = step["uses"], step.get("with", {})
                if action == "actions/checkout@v4":
                    fields(params, "")
                    continue
                check(action in ("actions/upload-artifact@v4", "actions/download-artifact@v4"),
                      f"不支持 uses {action}")
                fields(params, "name path")
                check(isinstance(params.get("name"), str) and re.fullmatch(r"[\w-][\w.-]{0,79}", params["name"]),
                      "with.name 无效")
                safe_path(params.get("path"))
        def visit(name, stack):
            check(name not in stack, "needs 循环依赖 " + name)
            if name not in order:
                for parent in jobs[name]["needs"]:
                    for dep in variants.get(parent, [parent]):
                        visit(dep, stack | {name})
                order.append(name)
        for name in jobs:
            field, location = "jobs." + name, getattr(jobs[name], "line", 1)
            visit(name, set())
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        raise ValueError(f"{path}:{location} {field} {exc}") from exc
    if not matched:
        raise NotTriggered(f"{path} 的 on 不匹配 {event} {ref}")
    return dict(jobs=jobs, order=order, env=doc.get("env", {}), event=event,
                **({"variants": variants} if variants else {}),
                ref=ref, sha256=hashlib.sha256(source.encode()).hexdigest(), parser=1)


def step_metadata(step):
    data = {key: step[key] for key in ("kind", "platform", "uses") if key in step}
    if step.get("with"):
        data["artifact"] = step["with"]["name"]
    return data


def describe_plan(plan):
    """A preview never contains scripts, interpolated values, or environment settings."""
    jobs = []
    for key in plan["order"]:
        job = plan["jobs"][key]
        steps = []
        for step in job["steps"]:
            item = step_metadata(step)
            action = item.pop("uses", "run")
            steps.append(dict(item, name=step.get("name") or action, action=action))
        jobs.append(dict(name=key, needs=job["needs"], image=job["image"], steps=steps))
    return jobs


def execute(plan, sha, runner, log, trace=None):
    """One NUC slot, deterministic order. The host never interprets run scripts."""
    results, failures = {}, set()
    github = {"github.ref": plan["ref"], "github.sha": sha, "github.event_name": plan["event"]}
    common = environment(plan, github, [])
    for name in plan["order"]:
        job = plan["jobs"][name]
        needs = job["needs"]
        deps = {p: plan.get("variants", {}).get(p, [p]) for p in needs}
        def outcome(ids):
            statuses = {results[i] for i in ids}
            return "failure" if "failure" in statuses else "skipped" if "skipped" in statuses else "success"
        outcomes = {p: outcome(ids) for p, ids in deps.items()}
        ok = all(state == "success" for state in outcomes.values())
        failed = any(failures.intersection(ids) for ids in deps.values())
        ctx = {**github, "success()": ok, "failure()": failed,
               **{f"needs.{p}.result": outcomes[p] for p in needs}}
        if failed:
            failures.add(name)
        if not enabled(job.get("if", "true"), ctx, needs):
            if trace:
                trace.mark(name, "skipped")
            results[name] = "skipped"
            log(f"{name} 已跳过")
            continue
        env = {**common, **environment(job, ctx, needs)}
        broken = False
        with trace.span(name) if trace else nullcontext() as job_entry:
            try:
                if hasattr(runner, "cache_job"):
                    runner.cache_job = name
                with runner.job(job["image"]) as worker:
                    for i, step in enumerate(job["steps"]):
                        ctx.update({"success()": not broken, "failure()": broken or failed})
                        ctx.update({"env." + k: v for k, v in env.items()})
                        label = str(step.get("name") or step.get("uses") or "run")
                        metadata = step_metadata(step)
                        if not enabled(step.get("if", "true"), ctx, needs, True):
                            if trace:
                                trace.mark(name, "skipped", label, **metadata)
                            continue
                        log(f"{name} · {i+1} {label}")
                        try:
                            with trace.span(name, label, **metadata) if trace else nullcontext():
                                if "run" in step:
                                    # Only repository workflows opt in to expression interpolation.
                                    script = step["run"] if plan.get("literal") else expand(step["run"], ctx, needs, True)
                                    worker.run(script, environment(step, ctx, needs, env))
                                elif step["uses"] == "actions/checkout@v4":
                                    worker.checkout()
                                else:
                                    action = worker.upload if "upload-" in step["uses"] else worker.download
                                    action(**step["with"])
                        except Exception as exc:
                            broken = True
                            log(f"{name} · {i+1} 失败 {exc}")
                    if hasattr(worker, "cache_failed"):
                        worker.cache_failed = broken
            except Exception as exc:
                broken = True
                log(f"{name} 执行失败 {exc}")
            if broken and job_entry is not None:
                job_entry["status"] = "failure"
        if broken:
            failures.add(name)
        results[name] = "failure" if broken else "success"
        log(f"{name} {results[name]}")
    return results
