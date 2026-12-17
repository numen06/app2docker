<script setup>
import { DialogRoot, DialogPortal, DialogOverlay, DialogContent, DialogTitle, DialogDescription } from "radix-vue";
import { Boxes, ChevronDown, X } from "lucide-vue-next";
import Button from "./button/Button.vue";
import DropdownMenu from "./dropdown/DropdownMenu.vue";
import DropdownMenuItem from "./dropdown/DropdownMenuItem.vue";

defineProps({ mobile: Boolean, collapsed: Boolean, groups: Array, active: String, version: String, update: Boolean, expanded: Array });
const open = defineModel("open", { type: Boolean });
defineEmits(["group", "navigate", "version"]);
</script>

<template>
  <DialogRoot v-model:open="open">
    <component :is="mobile ? DialogPortal : 'aside'" v-bind="mobile ? {} : { class: ['sticky top-0 h-dvh shrink-0 border-r bg-sidebar', collapsed ? 'w-16' : 'w-60'] }">
      <DialogOverlay v-if="mobile" class="fixed inset-0 z-40 bg-foreground/35" />
      <component :is="mobile ? DialogContent : 'div'"
        :class="['flex flex-col text-sidebar-foreground', mobile ? 'fixed inset-y-0 left-0 z-50 w-[min(18rem,86vw)] bg-background shadow-xl' : 'h-full bg-sidebar']">
        <div class="flex h-15 shrink-0 items-center gap-2.5 px-4">
          <RouterLink to="/" aria-label="App2Docker 首页" title="返回首页"
            class="flex items-center gap-2.5 rounded-lg text-inherit hover:no-underline focus-visible:ring-2 focus-visible:ring-ring">
            <span class="grid size-8 shrink-0 place-items-center rounded-lg bg-primary text-primary-foreground"><Boxes class="size-5"/></span>
            <DialogTitle v-if="mobile" class="font-semibold">App2Docker</DialogTitle>
            <strong v-else-if="!collapsed" class="tracking-tight">App2Docker</strong>
          </RouterLink>
          <Button v-if="mobile" size="icon" class="ml-auto" variant="ghost" aria-label="关闭菜单" @click="open=false"><X/></Button>
        </div>
        <DialogDescription v-if="mobile" class="sr-only">工作台主导航</DialogDescription>
        <nav aria-label="主导航" class="min-h-0 flex-1 space-y-4 overflow-y-auto px-2 pb-4" :class="{ 'overscroll-contain': mobile }">
          <section v-for="group in groups" :key="group.id">
            <DropdownMenu v-if="collapsed && !mobile">
              <template #trigger>
                <Button variant="ghost" :aria-label="group.label" :title="group.label" class="w-full"
                  :class="group.children.some(c=>c.id===active) && 'bg-sidebar-accent text-primary'"><AppIcon :name="group.icon"/></Button>
              </template>
              <DropdownMenuItem v-for="child in group.children" :key="child.id" @select="$emit('navigate',child.id)">
                <AppIcon :name="child.icon" class="mr-2"/>{{ child.label }}
              </DropdownMenuItem>
            </DropdownMenu>
            <template v-else>
              <Button v-if="group.id!=='home'" variant="ghost" size="sm" class="mb-1 w-full justify-between text-xs text-muted-foreground"
                :aria-expanded="expanded.includes(group.id)" @click="$emit('group',group.id)">
                {{ group.label }} <ChevronDown class="size-3.5" :class="!expanded.includes(group.id) && '-rotate-90'"/>
              </Button>
              <div v-show="group.id==='home'||expanded.includes(group.id)" class="space-y-1">
                <Button v-for="child in group.children" :key="child.id" variant="ghost"
                  :aria-current="child.id===active ? 'page' : undefined"
                  class="h-9 w-full justify-start gap-3 px-3 font-normal aria-[current=page]:bg-sidebar-accent aria-[current=page]:font-semibold aria-[current=page]:text-primary"
                  @click="$emit('navigate',child.id)">
                  <AppIcon :name="child.icon" class="size-4"/>{{ child.label }}
                </Button>
              </div>
            </template>
          </section>
        </nav>
        <div class="border-t p-2">
          <Button variant="ghost" class="w-full text-xs text-muted-foreground" aria-label="检查更新与发行说明" @click="open=false; $emit('version')">
            <AppIcon name="code-branch"/><span v-if="!collapsed||mobile">v{{version || '…'}} · 发行说明</span>
            <span v-if="update" class="size-2 rounded-full bg-primary" />
          </Button>
        </div>
      </component>
    </component>
  </DialogRoot>
</template>
