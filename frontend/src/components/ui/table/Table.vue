<template>
  <div
    class="panel w-full max-w-full overflow-x-auto overscroll-x-contain [-webkit-overflow-scrolling:touch]"
  >
    <table :class="['w-full caption-bottom text-sm tabular-nums', minWidthClass]">
      <slot />
    </table>
  </div>
</template>

<script setup>
defineProps({
  /** Tailwind min-width class, e.g. min-w-[48rem] for wide tables */
  minWidthClass: { type: String, default:"min-w-[36rem]" },
});
</script>
