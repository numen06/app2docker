<script setup>
import { ref, watch } from "vue";
import { Eye, EyeOff, LockKeyhole, Mail, UserRound } from "lucide-vue-next";
import Button from "@/components/ui/button/Button.vue";
import Input from "@/components/ui/input/Input.vue";
import Label from "@/components/ui/label/Label.vue";

defineOptions({ inheritAttrs: false });
const props = defineProps({
  id: { type: String, required: true },
  label: { type: String, required: true },
  type: { type: String, default: "text" },
  loading: Boolean,
});
const model = defineModel();
const visible = ref(false);
watch(() => props.loading, () => { visible.value = false; });
</script>

<template>
  <div class="space-y-2">
    <Label :for="id">{{ label }}</Label>
    <div class="relative">
      <component :is="type === 'password' ? LockKeyhole : type === 'email' ? Mail : UserRound"
        aria-hidden="true" class="pointer-events-none absolute left-3.5 top-1/2 size-[18px] -translate-y-1/2 text-slate-400"/>
      <Input :id="id" v-model="model" v-bind="$attrs" :type="visible ? 'text' : type"
        class="!h-12 rounded-lg pl-11 text-base" :class="{ 'pr-11': type === 'password' }"/>
      <Button v-if="type === 'password'" type="button" variant="ghost" size="icon"
        class="absolute right-1.5 top-1/2 -translate-y-1/2 text-slate-500"
        :aria-label="visible ? '隐藏密码' : '显示密码'" :aria-pressed="visible" @click="visible = !visible">
        <EyeOff v-if="visible"/><Eye v-else/>
      </Button>
    </div>
  </div>
</template>
