<script setup>
import { Check } from "lucide-vue-next";
import { StepperRoot, StepperItem, StepperTrigger, StepperIndicator, StepperTitle, StepperSeparator } from "radix-vue";
defineProps({ steps: { type: Array, required: true }, currentStep: { type: Number, required: true } });
defineEmits(["step-click"]);
</script>
<template>
  <StepperRoot :key="steps.length" :model-value="currentStep" class="panel mb-4 flex w-full items-start px-2 py-4 sm:p-5"
    @update:model-value="$emit('step-click', $event)">
    <StepperItem v-for="(step,index) in steps" :key="step.num" :step="step.num"
      :disabled="step.num > currentStep" class="relative flex min-w-0 flex-1 flex-col items-center gap-2">
      <StepperSeparator v-if="index < steps.length - 1"
        class="absolute top-4 right-[calc(-50%+1.25rem)] left-[calc(50%+1.25rem)] h-px"
        :class="currentStep > step.num ? 'bg-primary' : 'bg-border'" />
      <StepperTrigger type="button" :aria-label="step.label"
        class="rounded-full outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2">
        <StepperIndicator class="grid size-8 place-items-center rounded-full text-sm font-medium"
          :class="step.num <= currentStep ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground'">
          <Check v-if="step.num < currentStep" class="size-4" /><span v-else>{{ step.num }}</span>
        </StepperIndicator>
      </StepperTrigger>
      <StepperTitle class="text-center text-xs sm:text-sm"
        :class="step.num === currentStep ? 'font-semibold text-foreground' : 'text-muted-foreground'">{{ step.label }}</StepperTitle>
    </StepperItem>
  </StepperRoot>
</template>
