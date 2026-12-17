<template>
  <RadixDropdownMenuItem
    class="relative flex gap-2 cursor-pointer select-none items-center rounded-md px-2.5 py-2 text-sm outline-none hover:bg-muted focus:bg-muted data-[disabled]:pointer-events-none data-[disabled]:opacity-50"
    v-bind="$attrs"
  >
    <slot />
  </RadixDropdownMenuItem>
</template>

<script setup>
import { DropdownMenuItem as RadixDropdownMenuItem } from 'radix-vue'
</script>
