<template>
  <div
    :class="{ 'responsive-list': responsive || stacked, 'stacked-list': stacked }"
    class="panel w-full max-w-full overflow-x-auto overscroll-x-contain [-webkit-overflow-scrolling:touch]"
  >
    <table :class="['w-full caption-bottom text-sm tabular-nums', minWidthClass]">
      <slot />
    </table>
  </div>
</template>

<script setup>
defineProps({
  responsive: Boolean,
  stacked: Boolean,
  /** Tailwind min-width class, e.g. min-w-[48rem] for wide tables */
  minWidthClass: { type: String, default:"min-w-[36rem]" },
});
</script>

<style scoped>
/* Let each list assign named areas to the cells of its compact cards. */
@container workspace (width < 56rem) {
  .responsive-list { background: transparent; border: 0; box-shadow: none; }
  .responsive-list :deep(table), .responsive-list :deep(tbody) { display: block; }
  .responsive-list :deep(thead) { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .responsive-list :deep(tbody) {
    display: grid;
    gap: .875rem;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 23rem), 1fr));
  }
  .responsive-list :deep(tbody tr) {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-content: start;
    gap: .625rem;
    align-items: start;
    padding: 1rem;
    border: 1px solid hsl(var(--border));
    border-radius: var(--radius-xl);
    background: hsl(var(--card));
  }
  .responsive-list :deep(td) { padding: 0; min-width: 0; }
  .stacked-list :deep(tbody tr) {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: .5rem;
  }
  .stacked-list :deep(td[data-label]) {
    position: relative;
    padding-inline-start: 4.5rem;
    white-space: normal;
    overflow-wrap: anywhere;
  }
  .stacked-list :deep(td[data-label]::before) {
    content: attr(data-label);
    position: absolute;
    inset-inline-start: 0;
    color: hsl(var(--muted-foreground));
    font-size: .75rem;
    line-height: 1.25rem;
  }
  .stacked-list :deep(td:last-child:not([data-label])) {
    margin-top: auto;
    padding-top: .625rem;
    border-top: 1px solid hsl(var(--border));
  }
}
</style>
