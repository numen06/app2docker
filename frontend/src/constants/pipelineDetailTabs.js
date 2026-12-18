/** 流水线配置页 Tab（列表页仅浏览/运行，配置在独立页完成） */

export const PIPELINE_CONFIG_TAB_KEYS = ["basic","git","services","build","dockerfile","resource","webhook","post_webhook","other","links","yaml","flow",
];

export const PIPELINE_DETAIL_TAB_ALIASES = {
  edit:"basic",
  overview:"basic",
  history:"basic",
  permission:"basic",
  settings:"other",
};

const TAB_META = {
  links: { label:"关联", icon:"link" },
  yaml: { label:"YAML", icon:"code" },
  flow: { label:"Flow", icon:"code-branch" },
  basic: { label:"基本信息", icon:"info-circle" },
  git: { label:"Git 配置", icon:"code-branch" },
  services: { label:"多服务配置", icon:"layer-group" },
  build: { label:"构建 JSON", icon:"code" },
  dockerfile: { label:"Dockerfile", icon:"file-code" },
  resource: { label:"资源包", icon:"archive" },
  webhook: { label:"Webhook", icon:"link" },
  post_webhook: { label:"构建后 Webhook", shortLabel:"构建后回调", icon:"bell" },
  other: { label:"其他选项", icon:"sliders-h" },
};

export const PIPELINE_CONFIG_TABS = PIPELINE_CONFIG_TAB_KEYS.map((key) => ({
  key,
  ...TAB_META[key],
}));

export const PIPELINE_DETAIL_TABS = PIPELINE_CONFIG_TABS;
export const PIPELINE_DETAIL_TAB_KEYS = PIPELINE_CONFIG_TAB_KEYS;

export function normalizePipelineConfigTab(raw) {
  if (typeof raw !=="string" || !raw) return"basic";
  const mapped = PIPELINE_DETAIL_TAB_ALIASES[raw] || raw;
  return PIPELINE_CONFIG_TAB_KEYS.includes(mapped) ? mapped :"basic";
}

/** @deprecated 使用 normalizePipelineConfigTab */
export function normalizePipelineDetailTab(raw) {
  return normalizePipelineConfigTab(raw);
}

export function isPipelineConfigTab(tab) {
  return PIPELINE_CONFIG_TAB_KEYS.includes(tab);
}
