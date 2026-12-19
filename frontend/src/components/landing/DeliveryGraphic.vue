<script setup>
import { GitBranch, SquareTerminal, Server, FileCode2, Check, Box } from "lucide-vue-next";
const nodes = [
  { x: 94, y: 133, icon: GitBranch, color: '#f46545' },
  { x: 515, y: 102, icon: SquareTerminal, color: '#2774fa', label: 'AI + CLI' },
  { x: 551, y: 295, icon: Server, color: '#3358d4', label: 'Rust Agent' },
  { x: 117, y: 338, icon: FileCode2, color: '#7655da' },
];
</script>

<template>
  <svg viewBox="0 0 640 460" fill="none" aria-hidden="true" class="w-full overflow-visible" stroke-linecap="round" stroke-linejoin="round">
    <defs>
      <linearGradient id="face" x1="0" y1="0" x2="1" y2="1">
        <stop stop-color="#3a97ff"/><stop offset="1" stop-color="#1552ee"/>
      </linearGradient>
      <linearGradient id="side" x1="1" y1="1" x2="0" y2="0">
        <stop stop-color="#1033af"/><stop offset="1" stop-color="#2269ff"/>
      </linearGradient>
      <linearGradient id="lid" x1="0" y1="0" x2="1" y2="1">
        <stop stop-color="#89d2ff"/><stop offset=".56" stop-color="#4294ff"/><stop offset="1" stop-color="#316afa"/>
      </linearGradient>
      <linearGradient id="metal">
        <stop stop-color="#c5ddff"/><stop offset=".5" stop-color="#f6fbff"/><stop offset=".51" stop-color="#b5d3fa"/><stop offset="1" stop-color="#88b1f3"/>
      </linearGradient>
      <filter id="soft" x="-60%" y="-60%" width="220%" height="250%">
        <feDropShadow dx="0" dy="14" stdDeviation="14" flood-color="#1a55c8" flood-opacity=".2"/>
      </filter>
      <filter id="glow" x="-60%" y="-60%" width="220%" height="250%">
        <feDropShadow dx="0" dy="9" stdDeviation="8" flood-color="#004bfa" flood-opacity=".38"/>
      </filter>
      <path id="deck" d="M171 258q-14-8 0-16l133-73q16-9 32 0l133 73q14 8 0 16l-133 73q-16 9-32 0Z"/>
      <path id="rail" d="M164 250v16q0 4 7 8l133 73q16 9 32 0l133-73q7-4 7-8v-16"/>
    </defs>
    <g stroke="#aecbff" stroke-width="1.4" opacity=".85">
      <path d="M4 213 315 42l303 167M38 276l282 155 302-166M65 186l12 7-12 7-12-7zM552 198l12 7-12 7-12-7z" stroke-dasharray="4 7"/>
      <path d="M122 115l188-103 284 156M11 297l257 142M389 420l206-113M95 412l467-258" opacity=".45"/>
    </g>
    <g stroke="#578fff" stroke-width="2.4" stroke-dasharray="5 6">
      <path d="M94 148v33q0 9 10 15l147 81M515 127v30q0 10-10 16l-99 55M550 309l-42 23q-9 5-19 0l-89-49M117 353l112-64"/>
    </g>
    <g stroke="white" stroke-width="3" fill="#357cff">
      <circle cx="145" cy="219" r="6"/><circle cx="470" cy="192" r="6"/>
      <circle cx="487" cy="331" r="6"/><circle cx="168" cy="324" r="6"/>
    </g>
    <g filter="url(#soft)">
      <g transform="translate(0 39)">
        <use href="#rail" fill="url(#metal)"/>
        <use href="#deck" fill="#e8f2ff" stroke="#fff" stroke-width="2"/>
      </g>
      <g transform="translate(0 21)" filter="url(#glow)">
        <use href="#rail" fill="#2862f6"/>
        <use href="#deck" fill="#4785ff" stroke="#87c7ff" stroke-width="2"/>
      </g>
      <use href="#rail" fill="url(#metal)"/>
      <use href="#deck" fill="#f3f9ff" stroke="white" stroke-width="3"/>
      <use href="#deck" transform="translate(32 25) scale(.9)" stroke="#d3e6ff" stroke-width="1.6"/>
      <path d="m196 280 47 26" stroke="#8baee3" stroke-width="4"/>
      <path d="m401 302 6-3m5-3 6-3m5-3 6-3" stroke="#1b65eb" stroke-width="4"/>
    </g>
    <g filter="url(#glow)">
      <path d="M215 131 320 185v114q-6 0-12-3l-86-48q-7-4-7-12Z" fill="url(#face)"/>
      <path d="M425 131 320 185v114q6 0 12-3l86-48q7-4 7-12Z" fill="url(#side)"/>
      <path d="M222 140q-14-8 0-16l86-47q12-7 24 0l86 47q14 8 0 16l-86 48q-12 7-24 0Z" fill="url(#lid)" stroke="#94d2ff" stroke-width="2"/>
      <path d="M320 194v98" stroke="#acceff" stroke-width="2" opacity=".6"/>
      <Box x="281" y="93" :size="78" transform="translate(0 34) scale(1 .74)" color="white" stroke-width="2"/>
      <path d="m244 191 17 26-17 7m25 11 19 11" stroke="white" stroke-width="7"/>
      <g transform="matrix(1 -.56 0 1 346 211)" fill="#dceeff">
        <rect v-for="n in 3" :key="n" :x="(n-1)*19" :y="(3-n)*-7" width="13" :height="21+(3-n)*7" rx="3"/>
      </g>
    </g>
    <g v-for="n in nodes" :key="n.x" :transform="'translate('+n.x+' '+n.y+')'" filter="url(#soft)">
      <rect x="-36" y="-29" width="72" height="72" rx="20" fill="#bcdaff"/>
      <rect x="-36" y="-36" width="72" height="72" rx="20" fill="white" stroke="#dfedff" stroke-width="1.5"/>
      <text v-if="n.label" y="-50" text-anchor="middle" fill="#214578" font-size="20" font-weight="650">{{ n.label }}</text>
      <component :is="n.icon" x="-18" y="-18" :size="36" :color="n.color" :stroke-width="2"/>
    </g>
    <g transform="translate(364 354)" filter="url(#soft)">
      <rect width="154" height="52" rx="15" fill="white" stroke="#e6f1ff"/>
      <circle cx="29" cy="26" r="12" fill="#0cba88"/>
      <Check x="21" y="18" :size="16" color="white" :stroke-width="3"/>
      <text x="53" y="33" font-size="19" font-weight="600" fill="#193459">构建成功</text>
    </g>
  </svg>
</template>
