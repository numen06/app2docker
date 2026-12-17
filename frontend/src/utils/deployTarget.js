// The execution target's name is a label, independent of the host it points to.
export function targetHost(target) {
  if (typeof target === "string") return target.trim();
  return String(target?.host_name || target?.agent?.name || target?.host || "").trim();
}

export function targetAlias(target) {
  const alias = String(target?.name || "").trim();
  const host = targetHost(target);
  return alias && alias !== host && alias !== host + "-deploy" ? alias : "";
}

export function matchTargetHost(target, hosts) {
  const name = targetHost(target);
  const kind = target?.host_type || target?.mode;
  const candidates = hosts.filter(h => {
    const type = h.host_type || "ssh";
    // Legacy mode: agent also covered Portainer before host_type was introduced.
    if (!target?.host_type && kind === "agent") return type !== "ssh";
    return !kind || type === kind;
  });
  if (target?.host_id) {
    return candidates.find(h => String(h.host_id) === String(target.host_id)) || null;
  }
  const alias = String(target?.name || "").trim();
  const matches = candidates.filter(h => name
    ? h.name === name
    : alias && (h.name === alias || h.name + "-deploy" === alias));
  return matches.length === 1 ? matches[0] : null;
}
