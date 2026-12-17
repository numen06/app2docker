import { onBeforeRouteLeave } from "vue-router";
import { useTeamStore } from "@/stores/team";

export function taskLocation(taskId, tab = "logs") {
  return { name: "build-task", params: { taskId }, query: tab === "logs" ? {} : { tab } };
}

export function deploymentLocation(taskId, tab = "logs") {
  return { name: "deploy-task", params: { taskId }, query: tab === "logs" ? {} : { tab } };
}

export function deployConfigLocation(configId, tab = "config") {
  return { name: "deploy-config", params: { configId }, query: tab === "config" ? {} : { tab } };
}

// 只在当前历史记录保存列表位置。复制任务地址不会带上搜索条件。
export function useTaskListState(snapshot, stateKey = "taskList") {
  const team = useTeamStore();
  const saved = window.history.state?.[stateKey];
  onBeforeRouteLeave(to => {
    if (!to.meta.resource && !["build-task", "deploy-task", "deploy-config"].includes(to.name)) return;
    const taskList = { team: team.activeTeamId, data: snapshot() };
    window.history.replaceState({ ...window.history.state, [stateKey]: taskList }, "");
  });
  return saved && saved.team === team.activeTeamId ? saved.data : {};
}
