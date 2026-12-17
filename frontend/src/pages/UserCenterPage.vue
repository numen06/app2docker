<template>
  <div class="mx-auto space-y-4" :class="tab === 'password' ? 'max-w-xl' : 'max-w-6xl'">
    <div class="flex items-center justify-between gap-3">
      <div class="flex min-w-0 items-center gap-3">
        <span class="grid size-11 shrink-0 place-items-center rounded-full bg-primary/10 text-lg font-semibold text-primary">
          {{ username.slice(0, 1).toUpperCase() }}
        </span>
        <div class="min-w-0">
          <p class="truncate font-semibold" :title="username">{{ username }}</p>
          <p class="text-sm text-muted-foreground">{{ role }}</p>
        </div>
      </div>
      <Button variant="outline" size="sm" @click="goBack"><AppIcon name="arrow-left" /> 返回</Button>
    </div>
    <UiTabs :model-value="tab" @update:model-value="selectTab" :items="[
      { value: 'password', label: '修改密码', icon: 'lock' },
      { value: 'appkeys', label: 'CLI 认证', icon: 'key' }
    ]" />
    <Card>
      <CardContent class="p-4 sm:p-6">
        <ChangePasswordForm v-if="tab === 'password'" />
        <CliCredentialsPanel v-else />
      </CardContent>
    </Card>
  </div>
</template>

<script setup>
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useTeamStore } from "@/stores/team";
import { useAuthStore } from "@/stores/auth";
import Button from "@/components/ui/button/Button.vue";
import Card from "@/components/ui/card/Card.vue";
import CardContent from "@/components/ui/card/CardContent.vue";
import ChangePasswordForm from "@/components/ChangePasswordForm.vue";
import CliCredentialsPanel from "@/components/CliCredentialsPanel.vue";

defineProps({ username: { type: String, required: true } });
const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const team = useTeamStore();
const role = computed(() => auth.isGlobalAdmin ? "系统管理员" :
  ({ owner: "团队所有者", admin: "团队管理员", member: "团队成员" })[team.activeTeamRole] || "个人账号");
const tab = computed(() => route.query.tab === "appkeys" ? "appkeys" : "password");

function selectTab(value) {
  router.replace({ name: "user-center", query: value === "appkeys" ? { tab: value } : {} });
}

function goBack() {
  const back = window.history.state?.back;
  if (back?.startsWith("/app/") && !back.startsWith("/app/user-center")) router.back();
  else router.replace("/app/dashboard");
}
</script>
