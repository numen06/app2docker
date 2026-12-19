<script setup>
import { ref } from 'vue'
import { ArrowUpRight, Triangle, Coffee, Braces, Rabbit, Cog, Smartphone, Cpu, Binary, FileArchive, ChevronRight, CircleCheck } from 'lucide-vue-next'

const targets = [
  { name: 'Vue', icon: Triangle, color: '#099669', output: '静态站点', mode:'静态网站模板', title:'把 Vue 站点打成 Nginx 镜像', desc:'构建前端项目，把 dist 中的文件交给静态网站模板，或在仓库 Dockerfile 中完成编译和托管。', result:'dist / Nginx 镜像' },
  { name: 'Java', icon: Coffee, color: '#ed6b30', output: 'JAR', mode:'内置模板', title:'从源码或 JAR 构建 Java 服务', desc:'按项目选择 JDK 和构建方式。已有 JAR 可以直接上传，源码项目可以从 Git 触发构建。', result:'JAR / 服务镜像' },
  { name: 'Python', icon: Braces, color: '#3974ba', output: '服务与脚本', mode:'内置模板 · 文件工作流', title:'部署 Python 服务或分发脚本', desc:'按 Python 版本安装依赖、配置入口和端口。也可以用文件工作流测试脚本并归档可分发的程序包。', result:'服务镜像 / .pyz' },
  { name: 'Go', icon: Rabbit, color: '#009fc6', output: '服务与网关', mode:'内置模板 · 文件流水线', title:'一次交叉编译，按平台独立归档', desc:'用 Go 工具链生成多个目标文件，在 build.outputs 中列出平台、主文件和配套文件。每个平台可以单独下载和校验。', result:'Linux / macOS / Windows' },
  { name: 'Rust', icon: Cog, color: '#ab542d', output: '原生程序', mode:'自定义工作流', title:'用 Cargo 交付 Rust 程序', desc:'使用带 Rust 工具链和依赖缓存的构建镜像，按锁文件编译并归档 release 程序。也可用项目 Dockerfile 构建镜像。', result:'可执行文件 / 容器镜像' },
  { name: 'Android', icon: Smartphone, color: '#239555', output: 'APK', mode:'Android QA 预设', title:'生成可追踪的 Android 验证包', desc:'对匹配预设的项目执行测试、打包和签名校验，按提交和版本号查找 APK、符号文件与校验清单。', result:'APK / 调试符号' },
  { name: 'ESP32', icon: Cpu, color: '#6d52cf', output: '嵌入式固件', mode:'自定义工作流', title:'用 ESP-IDF 构建 ESP32 固件', desc:'准备对应芯片的工具链与离线组件，按版本编译应用固件并归档。OTA 签名和下发需要单独授权。', result:'应用固件 .bin' },
  { name: 'BIN', icon: Binary, color: '#475569', output: '二进制制品', mode:'文件工作流', title:'按版本管理二进制制品', desc:'将编译输出、目标平台说明与摘要一起上传。下载后核对文件完整性，区分应用镜像、整片固件和不同硬件版本。', result:'.bin / SHA256SUMS' },
  { name: 'ZIP', icon: FileArchive, color: '#be7917', output: '压缩包', mode:'文件上传 · 文件工作流', title:'上传源码包或生成 ZIP 交付包', desc:'把站点文件压缩为 ZIP 上传构建，也可在工作流内把产物、说明和校验文件一起打包，解压核对后再归档。', result:'.zip' },
]
const selected = ref(0)
</script>

<template>
  <section id="targets" class="mx-auto max-w-[1240px] scroll-mt-20 px-5 pb-8 pt-12 sm:px-8 lg:pt-14">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <h2 class="text-2xl font-bold tracking-tight sm:text-3xl">从 Web 应用到嵌入式固件</h2>
      <div class="flex items-center gap-4">
        <RouterLink to="/support/validation" class="text-sm text-slate-600">查看验证记录</RouterLink>
        <RouterLink to="/support/packaging" class="inline-flex items-center gap-1 text-sm font-medium">打包指南 <ArrowUpRight class="size-4"/></RouterLink>
      </div>
    </div>
    <div class="mt-7 grid grid-cols-3 gap-2 sm:gap-3 lg:grid-cols-9" role="group" aria-label="项目与制品类型">
      <UiButton v-for="(target,i) in targets" :key="target.name" variant="outline" size="compact" :aria-pressed="selected === i"
        class="h-auto min-w-0 flex-col gap-1 rounded-xl px-1 py-4 shadow-none hover:border-blue-300 hover:bg-blue-50/60"
        :class="selected === i ? 'border-blue-500 bg-blue-50/60 ring-1 ring-blue-500' : ''" @click="selected = i">
        <component :is="target.icon" :color="target.color" class="mb-1 size-6 sm:size-7"/>
        <span class="font-semibold sm:text-base">{{ target.name }}</span>
        <span class="hidden text-xs font-normal text-slate-500 sm:block">{{ target.output }}</span>
      </UiButton>
    </div>
    <div class="mt-4 panel bg-canvas p-5 sm:px-7 sm:py-6" aria-live="polite">
      <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3 class="font-semibold sm:text-lg">{{ targets[selected].title }}</h3>
        <span class="rounded-md bg-primary/10 px-2 py-1 text-xs text-primary">{{ targets[selected].mode }}</span>
        <RouterLink :to="['Go','Android'].includes(targets[selected].name) ? '/support/validation#step-1' : '/support/validation#step-2'"
          class="inline-flex items-center gap-1 text-xs font-medium text-emerald-700">
          <CircleCheck class="size-4"/>{{ ['Go','Android'].includes(targets[selected].name) ? '项目打包已验证' : '样例打包已验证' }}
        </RouterLink>
      </div>
      <p class="mt-2 max-w-4xl text-sm leading-6 text-slate-600">{{ targets[selected].desc }}</p>
      <div class="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm">
        <span class="text-slate-500">交付物 <span class="ml-2 font-mono text-slate-800">{{ targets[selected].result }}</span></span>
        <RouterLink :to="'/support/packaging#step-'+(selected+1)" class="inline-flex items-center gap-1 font-medium">查看 {{ targets[selected].name }} 打包步骤 <ChevronRight class="size-4"/></RouterLink>
      </div>
    </div>
  </section>
</template>
