<script setup>
import { computed, ref, watch } from "vue";
import axios from "axios";
import { useTeamStore } from "@/stores/team";
import { showConfirm } from "@/composables/useConfirm";
import { toastError, toastSuccess } from "@/utils/notify";
const store = useTeamStore();
const team = computed(() => store.activeTeamId);
const state = ref({items:[]}), node = ref(""), pipeline = ref(""), loading = ref(false);
const visible = computed(() => state.value.items.filter(r => (!node.value || r.node === node.value)
  && (!pipeline.value || (r.pipeline || "manual") === pipeline.value)));
const options = key => Object.fromEntries(state.value.items.map(r => [r[key] || "manual",r[key+"_name"]]));
const size = n => n == null ? "—" : (n/1048576).toFixed(1)+" MiB";
const endpoint = "/api/dependency-caches";
let sequence = 0;
async function refresh() {
  const id = ++sequence;
  loading.value = true;
  try {
    if (!team.value) return;
    const {data} = await axios.get(endpoint,{params:{team_id:team.value}});
    if (id === sequence) state.value = data;
  } catch (e) { toastError(e.response?.data?.detail || "读取缓存失败"); }
  finally { if (id === sequence) loading.value = false; }
}
watch(team, () => {
  node.value = pipeline.value = "";
  state.value = {items:[]};
  refresh();
}, {immediate:true});
async function clear(item) {
  const scope = team.value;
  if (!await showConfirm({message:item ? "清除此缓存？下次构建将重新下载依赖。" : "清理本团队所有过期和失效缓存？"}) || scope !== team.value) return;
  loading.value = true;
  try {
    const {data} = await axios.delete(endpoint+"/"+(item?.key || "expired"),{params:{team_id:scope}});
    toastSuccess("已清理 "+data.removed+" 项");
  } catch(e) { toastError(e.response?.data?.detail || "缓存清理失败"); }
  finally { await refresh(); }
}
</script>
<template>
  <section class="min-w-0 space-y-4 p-4 text-sm">
    <div class="flex flex-wrap items-center gap-2">
      <UiNativeSelect class="w-full sm:w-44" v-model="node" aria-label="缓存节点">
        <option value="">全部节点</option><option v-for="(name,id) in options('node')" :key="id" :value="id">{{ name }}</option>
      </UiNativeSelect>
      <UiNativeSelect class="w-full sm:w-52" v-model="pipeline" aria-label="缓存流水线">
        <option value="">全部流水线</option><option v-for="(name,id) in options('pipeline')" :key="id" :value="id">{{ name }}</option>
      </UiNativeSelect>
      <UiButton variant="outline" :disabled="loading" @click="refresh">刷新</UiButton>
      <UiButton v-if="state.manage" variant="outline" :disabled="loading" @click="clear()">清理过期缓存</UiButton>
    </div>
    <p v-if="state.days" class="text-muted-foreground">{{ visible.length }} 项 · 卷占用 {{ size(visible.reduce((n,r)=>n+(r.size || 0),0)) }} · {{ state.days }} 天未使用过期 · {{ state.disabled ? "全局已关闭" : "默认启用类型 "+(state.types || "无") }}</p>
    <p v-if="!visible.length" class="py-8 text-center text-muted-foreground">{{ loading ? "正在加载…" : "暂无匹配的构建缓存" }}</p>
    <div v-for="item in visible" :key="item.key" class="flex flex-wrap items-center gap-3 border-t pt-3">
      <div class="min-w-0 flex-1 basis-60 break-all">
        <div class="font-medium">{{ item.pipeline_name }} · {{ item.ref }} · {{ item.job }}</div>
        <div class="text-muted-foreground">{{ item.node_name }} · {{ item.engine }} · {{ item.tools.join(" / ") }}</div>
      </div>
      <div class="text-xs leading-5">{{ item.busy ? "使用中" : item.failed ? "已失效" : item.runs + " 次成功" }} · {{ item.layers == null ? size(item.size) : "上次命中 " + item.layers + " 层" }}
        <div class="text-muted-foreground">{{ new Date(item.used*1000).toLocaleString() }}</div>
      </div>
      <UiButton v-if="state.manage" size="sm" variant="outline" :disabled="item.busy || loading" @click="clear(item)">{{ item.engine === 'buildkit' ? "失效" : "清除" }}</UiButton>
    </div>
    <p class="text-xs text-muted-foreground">仅统计专用卷。BuildKit 缓存失效后，磁盘空间由所在节点的构建器回收。</p>
  </section>
</template>
