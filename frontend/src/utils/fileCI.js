export const fileModes = {
  "feige-android": "Android · ARM64",
  "feige-gateway": "网关 · 原生构建",
  matrix: "原生文件构建",
  github_actions: "GitHub Actions · 核心语法",
};
export const isFileCI = (form) => Object.hasOwn(fileModes, form?.project_type);
export function declaredOutputs(build) {
  return build?.outputs ?? build?.strategy?.matrix?.include;
}
export function filePayload(form) {
  if (!isFileCI(form)) return {};
  const actions = form.project_type === "github_actions";
  return {
    config_source: actions ? "github_actions" : "native",
    workflow_path: actions ? form.workflow_path?.trim() : null,
    branch: actions || form.project_type === "matrix" || (form.project_type === "feige-android" && form.branch === "master" && form.pipeline_id) ? form.branch : "dev",
    push_mode: "single", push: false, push_registry: null, selected_services: [],
    service_push_config: {}, service_template_params: {}, resource_package_configs: [],
    post_build_webhooks: [], cron_expression: null, branch_tag_mapping: {},
    use_project_dockerfile: true, tag_build_enabled: actions && form.tag_build_enabled,
  };
}
