import { declaredOutputs } from "./fileCI.js";
import { dump, load, JSON_SCHEMA } from "js-yaml";

export const stages = { publish: "发布渠道", deploy: "部署任务", downstream: "下游流水线" };
export const cacheTools = ["gradle","dart-pub","maven","npm","pnpm","yarn","go","cargo","pip","uv","esp-idf","platformio"];
export const groups = Object.keys(stages);

export function pipelineYaml(form, flow = form.flow) {
  const build = { ...form.flow?.build, ref: form.pipeline_id, type: form.project_type };
  if (flow?.cache) build.cache = flow.cache;
  if (form.workflow_path) build.workflow = form.workflow_path;
  if (form.profile) build.profile = form.profile;
  const push = {
    strategy: form.webhook_branch_strategy || "use_push",
    mapping: (form.branch_tag_mapping || []).filter(r => r.branch).map(({branch,tag}) => ({branch,tag})),
  };
  const doc = {
    name: form.name,
    trigger: { branch: form.branch, push, ...(form.trigger_schedule ? { cron: form.cron_expression } : {}) },
    build,
  };
  for (const kind of groups) if (flow?.[kind]?.length) doc[kind] = flow[kind];
  return dump(doc, { noRefs: true, lineWidth: -1, schema: JSON_SCHEMA });
}

function fields(value, names, path) {
  if (!value || Array.isArray(value) || typeof value !== "object") throw Error(path + " 应为对象");
  for (const name of Object.keys(value)) {
    if (!names.includes(name)) throw Error(path + " 不支持字段 " + name);
  }
}

export function applyPipelineYaml(text, form) {
  if (text.length > 65536) throw Error("YAML 过大");
  const doc = load(text, { schema: JSON_SCHEMA, maxAliasCount: 0 });
  fields(doc, ["name", "trigger", "build", ...groups], "流水线");
  fields(doc.build, ["ref", "type", "profile", "workflow", "cache", "outputs", "name", "strategy", "prepare", "setup", "run", "version_file", "directory", "source_paths"], "build");
  fields(doc.trigger, ["branch", "cron", "push"], "trigger");
  const push = doc.trigger.push;
  if (push) {
    fields(push, ["strategy","mapping"], "trigger.push");
    if (!["select_branches","filter_match","use_configured","use_push"].includes(push.strategy) ||
        !Array.isArray(push.mapping) || push.mapping.some(row => {
          fields(row, ["branch","tag"], "trigger.push.mapping");
          return typeof row.branch !== "string" || !row.branch || typeof row.tag !== "string";
        })) throw Error("请检查 Webhook 策略和分支映射");
  }
  if (doc.build.ref !== form.pipeline_id || doc.build.type !== form.project_type ||
      (doc.build.workflow || "") !== (form.workflow_path || "")) {
    throw Error("构建引用、类型与工作流须与本流水线一致，请在基本信息中选择");
  }
  if (![doc.name, doc.trigger.branch, doc.trigger.cron ?? "", doc.build.profile ?? ""]
    .every(v => typeof v === "string") || !doc.name.trim()) throw Error("请检查名称、分支、定时和 profile");
  const next = { source: "platform" };
  const {ref, type, profile, workflow, cache, ...build} = doc.build;
  if (cache !== undefined) {
    fields(cache, ["mode", "presets", "paths"], "build.cache");
    const mode = cache.mode ?? "auto", presets = cache.presets ?? [], paths = cache.paths ?? [];
    if (!["off", "auto", "custom"].includes(mode) || !Array.isArray(presets) || !Array.isArray(paths)
        || presets.some(x => !cacheTools.includes(x)) || paths.length > 4
        || paths.some(x => typeof x !== "string" || !/^\.cache\/[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}$/.test(x))
        || new Set(paths).size !== paths.length || new Set(presets).size !== presets.length
        || (mode === "custom") !== Boolean(presets.length + paths.length)) throw Error("build.cache 模式、预设或路径不正确");
    next.cache = cache;
  }
  if (Object.keys(build).length) {
    if (!["matrix", "feige-gateway"].includes(type)) throw Error("请选择原生文件构建执行器");
    if (("outputs" in build) === ("strategy" in build)) throw Error("请选择 outputs 或 strategy 其中一种");
    if ("strategy" in build) {
      fields(build.strategy, ["matrix"], "build.strategy");
      fields(build.strategy.matrix, ["include"], "build.strategy.matrix");
    }
    const rows = declaredOutputs(build);
    if (!Array.isArray(rows) || !rows.length || rows.length > 16 ||
        !build.directory || typeof build.run !== "string" || !build.run.trim())
      throw Error("请配置产物目录、构建命令和 1 至 16 份产物");
    const seen = new Set();
    for (const row of rows) {
      fields(row, ["platform","file","format","companions"], "构建产物");
      if (!row.platform || !row.file || seen.has(row.platform) ||
          (row.companions && !Array.isArray(row.companions))) throw Error("缺少平台、产物路径或存在重复目标");
      seen.add(row.platform);
    }
    next.build = build;
  }
  for (const kind of groups) {
    if (!(kind in doc)) continue;
    const rows = doc[kind];
    if (!Array.isArray(rows) || rows.length > 32) throw Error(kind + " 应为最多 32 项的列表");
    next[kind] = rows.map((row, i) => {
      fields(row, ["artifact", "artifacts", "ref", "mode"], kind + "[" + i + "]");
      if (typeof row.ref !== "string" || !row.ref || !["manual", "auto"].includes(row.mode ?? "manual"))
        throw Error(kind + " 请检查目标和执行方式");
      if ("artifacts" in row) {
        if (kind !== "deploy" || "artifact" in row || !row.artifacts || Array.isArray(row.artifacts) ||
          typeof row.artifacts !== "object" || !Object.values(row.artifacts).length ||
          Object.values(row.artifacts).some(v => typeof v !== "string" || !v)) throw Error("请检查服务与产物映射");
      } else if (typeof row.artifact !== "string" || !row.artifact) throw Error(kind + " 缺少来源产物");
      return { ...row, mode: row.mode ?? "manual" };
    });
  }
  if (push) {
    form.webhook_branch_strategy = push.strategy;
    const current = (form.branch_tag_mapping || []).filter(r => r.branch).map(({branch,tag}) => ({branch,tag}));
    if (JSON.stringify(current) !== JSON.stringify(push.mapping)) form.branch_tag_mapping = push.mapping;
  }
  Object.assign(form, { name: doc.name, branch: doc.trigger.branch, profile: doc.build.profile || "",
    trigger_schedule: Boolean(doc.trigger.cron), cron_expression: doc.trigger.cron || "", flow: next });
}
